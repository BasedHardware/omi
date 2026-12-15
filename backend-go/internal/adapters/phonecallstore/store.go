// Package phonecallstore implements the phone-calls unit's storage ports: the owner's
// verified numbers and the pending row of a number being verified on Firestore, the stored
// override of the plan limits, and the free plan's monthly counter on Redis.
//
// Every Firestore read runs in docstore.ReadTenant or docstore.FencedRead and every write in docstore.Fenced, so
// an account being deleted is refused by the store, and every decision is made on documents
// read in the transaction that writes. A sealed number that does not open is an error,
// never returned as text.
package phonecallstore

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	numbersCollection = "phone_numbers"
	pendingCollection = "pending_verifications"
	configCollection  = "phone_call_config"
	configDocument    = "default"
	// listLimit is the most records one scan reads. A scan that fills the page is refused,
	// not truncated.
	listLimit = 500
)

// Store is the unit's Firestore adapter. It is safe for concurrent use.
type Store struct {
	docs  *docstore.Store
	codec crypt.Codec
	newID func() (string, error)
}

// New returns a Store. codec seals and opens numbers under the deployment secret Python
// uses; newID names a new record, UUID4 in production.
func New(docs *docstore.Store, codec crypt.Codec, newID func() (string, error)) *Store {
	return &Store{docs: docs, codec: codec, newID: newID}
}

// UUID4 returns a random version-4 UUID, the id Python gives a new record.
func UUID4() (string, error) {
	var raw [16]byte
	if _, err := rand.Read(raw[:]); err != nil {
		return "", err
	}
	raw[6] = raw[6]&0x0f | 0x40
	raw[8] = raw[8]&0x3f | 0x80
	text := hex.EncodeToString(raw[:])
	return strings.Join([]string{text[:8], text[8:12], text[12:16], text[16:20], text[20:]}, "-"), nil
}

// hashOf is the lowercase hex SHA-256 of a number: the stored phone_number_hash, and the
// pending row's document id.
func hashOf(phone string) string {
	digest := sha256.Sum256([]byte(phone))
	return hex.EncodeToString(digest[:])
}

func ownerRef(owner string) (docstore.Ref, error) { return docstore.Doc("users", owner) }

func numberRef(owner, id string) (docstore.Ref, error) {
	return docstore.Doc("users", owner, numbersCollection, id)
}

func pendingRef(phone string) (docstore.Ref, error) {
	return docstore.Doc(pendingCollection, hashOf(phone))
}

// storedNumber is a record as Python writes it. phone_number_hash is present only on a
// sealed record.
type storedNumber struct {
	ID                  string  `firestore:"id"`
	PhoneNumber         string  `firestore:"phone_number"`
	FriendlyName        *string `firestore:"friendly_name"`
	TwilioSID           *string `firestore:"twilio_sid"`
	VerifiedAt          string  `firestore:"verified_at"`
	IsPrimary           bool    `firestore:"is_primary"`
	DataProtectionLevel string  `firestore:"data_protection_level"`
	PhoneNumberHash     string  `firestore:"phone_number_hash,omitempty"`
}

// numberFields are the stored fields a scan projects.
func numberFields() []string {
	return []string{"id", "phone_number", "phone_number_hash", "friendly_name", "twilio_sid", "verified_at",
		"is_primary", "data_protection_level"}
}

// scanned is one record as read: what the rules need, and its fields.
type scanned struct {
	row    rules.Row
	fields map[string]any
}

// text is a stored string field, empty when the field is absent or not a string.
func text(value any) string {
	if s, isText := value.(string); isText {
		return s
	}
	return ""
}

// scan reads the owner's records in document order, the order Python streams them in.
func scan(tx *docstore.Tx, owner string) ([]scanned, error) {
	parent, err := ownerRef(owner)
	if err != nil {
		return nil, err
	}
	return scanPage(tx.ScanChildren, parent)
}

func scanPage[P any](scanChildren func(P, docstore.GroupScan) ([]docstore.ScanRow, error), parent P) ([]scanned, error) {
	rows, err := scanChildren(parent, docstore.GroupScan{Collection: numbersCollection,
		Fields: numberFields(), Limit: listLimit})
	if err != nil {
		return nil, err
	}
	if len(rows) == listLimit {
		return nil, phonecalls.ErrNumbersOverflow
	}
	records := make([]scanned, 0, len(rows))
	for _, row := range rows {
		records = append(records, scanned{fields: row.Fields, row: rules.Row{
			ID: row.Path[strings.LastIndex(row.Path, "/")+1:], Number: text(row.Fields["phone_number"]),
			Hash: text(row.Fields["phone_number_hash"])}})
	}
	return records, nil
}

func rowsOf(records []scanned) []rules.Row {
	rows := make([]rules.Row, 0, len(records))
	for _, record := range records {
		rows = append(rows, record.row)
	}
	return rows
}

// open returns a record's number in the clear. Only a record at the exact level enhanced
// is sealed, as in Python.
func (s *Store) open(owner string, fields map[string]any) (string, error) {
	stored, isText := fields["phone_number"].(string)
	if !isText {
		return "", nil
	}
	if !rules.Seals(text(fields["data_protection_level"])) {
		return stored, nil
	}
	plain, err := s.codec.Open(owner, stored)
	if err != nil {
		return "", phonecalls.ErrNumberUnreadable
	}
	return string(plain), nil
}
