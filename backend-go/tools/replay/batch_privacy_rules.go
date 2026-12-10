package main

import (
	"crypto/sha256"
	"encoding/hex"
	"strings"
)

var batchPrivacyStateFields = []string{"generation", "account_epoch", "purging", "blocked", "memo_blocked"}

const batchPrivacyMemoRuleReason = "both batch privacy memo tokens are fresh UUIDv4 hex values; schema and seeded privacy state match and Go document operations stay within Python's budget"

func batchPrivacyWithinBudget(python, goRun *observation) bool {
	if !python.Cost.Measured || !goRun.Cost.Measured {
		return false
	}
	reference, candidate := python.Cost.Firestore, goRun.Cost.Firestore
	return candidate.BatchPrivacyDocumentReads <= reference.BatchPrivacyDocumentReads &&
		candidate.BatchPrivacyDocumentWrites <= reference.BatchPrivacyDocumentWrites &&
		candidate.BatchPrivacyDocumentDeletes <= reference.BatchPrivacyDocumentDeletes
}

func batchPrivacyDocumentPath(owner string) string {
	if owner == "" {
		return ""
	}
	key := sha256.Sum256([]byte(owner))
	return "batch_pipeline_privacy/" + hex.EncodeToString(key[:])
}

func samePrivacyField(left, right map[string]any, field string) bool {
	leftValue, leftExists := left[field]
	rightValue, rightExists := right[field]
	return leftExists == rightExists && (!leftExists || equalReplayValue(leftValue, rightValue))
}

func privacyStateEqual(left, right map[string]any) bool {
	for _, field := range batchPrivacyStateFields {
		if !samePrivacyField(left, right, field) {
			return false
		}
	}
	return true
}

func privacyStateMatchesSeed(run *observation) bool {
	return run != nil && run.BatchPrivacy != nil && run.BatchPrivacy.Seed.Fields != nil &&
		run.BatchPrivacy.Final.Fields != nil && privacyStateEqual(run.BatchPrivacy.Seed.Fields, run.BatchPrivacy.Final.Fields)
}

func batchPrivacySnapshotValid(snapshot batchPrivacySnapshot) bool {
	return snapshot.Fields != nil && (snapshot.Exists || len(snapshot.Fields) == 0)
}

func batchPrivacyRelevant(run *observation) bool {
	if run == nil {
		return false
	}
	if evidence := run.BatchPrivacy; evidence != nil {
		if evidence.Seed.Exists || evidence.Final.Exists || len(evidence.Seed.Fields) != 0 || len(evidence.Final.Fields) != 0 {
			return true
		}
	}
	if run.Cost.Firestore.BatchPrivacyDocumentReads != 0 ||
		run.Cost.Firestore.BatchPrivacyDocumentWrites != 0 || run.Cost.Firestore.BatchPrivacyDocumentDeletes != 0 {
		return true
	}
	for path := range run.Derived {
		if strings.HasPrefix(path, "batch_pipeline_privacy/") {
			return true
		}
	}
	return false
}

func batchPrivacySnapshotMatchesDerived(run *observation) bool {
	path := batchPrivacyDocumentPath(run.OwnerID)
	doc, ok := run.Derived[path].(map[string]any)
	if !ok || run.BatchPrivacy == nil || !run.BatchPrivacy.Final.Exists {
		return false
	}
	for _, field := range []string{"memo_token", "memo_schema", "generation", "account_epoch", "purging", "blocked", "memo_blocked"} {
		if !samePrivacyField(run.BatchPrivacy.Final.Fields, doc, field) {
			return false
		}
	}
	return true
}

func batchPrivacyEvidenceValid(python, goRun *observation) bool {
	if python == nil || goRun == nil || python.OwnerID == "" || python.OwnerID != goRun.OwnerID ||
		!batchPrivacyRelevant(python) || !batchPrivacyRelevant(goRun) {
		return false
	}
	for _, run := range []*observation{python, goRun} {
		if run.BatchPrivacy == nil || !batchPrivacySnapshotValid(run.BatchPrivacy.Seed) ||
			!batchPrivacySnapshotValid(run.BatchPrivacy.Final) || !run.BatchPrivacy.Final.Exists ||
			run.SeededTokenHashes == nil || !run.Cost.Measured || !privacyStateMatchesSeed(run) ||
			!batchPrivacySnapshotMatchesDerived(run) {
			return false
		}
		if !freshBatchPrivacyMemo(run) {
			return false
		}
		if _, exists := run.BatchPrivacy.Final.Fields["memo_schema"]; !exists {
			return false
		}
	}
	py, candidate := python.BatchPrivacy, goRun.BatchPrivacy
	return py.Seed.Exists == candidate.Seed.Exists && py.Final.Exists == candidate.Final.Exists &&
		py.Final.Fields["memo_token"] != candidate.Final.Fields["memo_token"] &&
		privacyStateEqual(py.Seed.Fields, candidate.Seed.Fields) &&
		privacyStateEqual(py.Final.Fields, candidate.Final.Fields) &&
		samePrivacyField(py.Final.Fields, candidate.Final.Fields, "memo_schema")
}

func freshBatchPrivacyMemo(run *observation) bool {
	token, ok := run.BatchPrivacy.Final.Fields["memo_token"].(string)
	seedToken := run.BatchPrivacy.Seed.Fields["memo_token"]
	return run.SeededTokenHashes != nil && ok && uuid4Hex.MatchString(token) &&
		!seededHomeToken(run, token) && seedToken != token
}

func approvedBatchPrivacyDifference(path string, python, goRun *observation) string {
	parts := pointerParts(path)
	if len(parts) != 3 || parts[0] != "derived_documents" ||
		(parts[2] != "memo_token" && parts[2] != "memo_schema") {
		return ""
	}
	expected := batchPrivacyDocumentPath(python.OwnerID)
	if expected == "" || parts[1] != expected || !batchPrivacyEvidenceValid(python, goRun) ||
		!batchPrivacyWithinBudget(python, goRun) {
		return ""
	}
	return batchPrivacyMemoRuleReason
}

func validateBatchPrivacyEvidence(diffs *[]difference, side string, run *observation) {
	if !batchPrivacyRelevant(run) {
		return
	}
	path := batchPrivacyDocumentPath(run.OwnerID)
	base := "/" + side + "/batch_pipeline_privacy"
	if run.BatchPrivacy == nil || !batchPrivacySnapshotValid(run.BatchPrivacy.Seed) ||
		!batchPrivacySnapshotValid(run.BatchPrivacy.Final) {
		addDifference(diffs, base+"/evidence", "missing_evidence")
		return
	}
	if !run.BatchPrivacy.Final.Exists {
		addDifference(diffs, base+"/final", "missing_document")
	}
	if run.SeededTokenHashes == nil {
		addDifference(diffs, base+"/seeded_tokens", "missing_evidence")
	}
	for _, field := range batchPrivacyStateFields {
		if !samePrivacyField(run.BatchPrivacy.Seed.Fields, run.BatchPrivacy.Final.Fields, field) {
			addDifference(diffs, "/"+side+"/derived_documents/"+escapePointer(path)+"/"+field, "invalid_binding")
		}
	}
	token, ok := run.BatchPrivacy.Final.Fields["memo_token"].(string)
	seedToken, seedTokenExists := run.BatchPrivacy.Seed.Fields["memo_token"].(string)
	if !ok || !uuid4Hex.MatchString(token) || seededHomeToken(run, token) || (seedTokenExists && seedToken == token) {
		addDifference(diffs, "/"+side+"/derived_documents/"+escapePointer(path)+"/memo_token", "invalid_binding")
	}
	if _, exists := run.BatchPrivacy.Final.Fields["memo_schema"]; !exists {
		addDifference(diffs, "/"+side+"/derived_documents/"+escapePointer(path)+"/memo_schema", "missing_evidence")
	}
	if !batchPrivacySnapshotMatchesDerived(run) {
		addDifference(diffs, base+"/final_snapshot", "invalid_binding")
	}
	if !run.Cost.Measured {
		addDifference(diffs, "/"+side+"/firestore_operations/batch_pipeline_privacy_document", "invalid_operations")
	}
}

func validateBatchPrivacyPair(diffs *[]difference, python, goRun *observation) {
	if !batchPrivacyRelevant(python) && !batchPrivacyRelevant(goRun) {
		return
	}
	if python.Cost.Measured && goRun.Cost.Measured && !batchPrivacyWithinBudget(python, goRun) {
		addDifference(diffs, "/go/firestore_operations/batch_pipeline_privacy_document", "invalid_operations")
	}
	pySnapshots := batchPrivacyPairSnapshotPresent(diffs, "python", python)
	goSnapshots := batchPrivacyPairSnapshotPresent(diffs, "go", goRun)
	if !pySnapshots || !goSnapshots {
		return
	}
	path := batchPrivacyDocumentPath(python.OwnerID)
	if token, ok := python.BatchPrivacy.Final.Fields["memo_token"].(string); ok && token == goRun.BatchPrivacy.Final.Fields["memo_token"] {
		addDifference(diffs, "/derived_documents/"+escapePointer(path)+"/memo_token", "invalid_binding")
	}
	for _, field := range batchPrivacyStateFields {
		if !samePrivacyField(python.BatchPrivacy.Seed.Fields, goRun.BatchPrivacy.Seed.Fields, field) ||
			!samePrivacyField(python.BatchPrivacy.Final.Fields, goRun.BatchPrivacy.Final.Fields, field) {
			addDifference(diffs, "/derived_documents/"+escapePointer(path)+"/"+field, "invalid_binding")
		}
	}
}

func batchPrivacyPairSnapshotPresent(diffs *[]difference, side string, run *observation) bool {
	if run != nil && run.BatchPrivacy != nil && batchPrivacySnapshotValid(run.BatchPrivacy.Seed) &&
		batchPrivacySnapshotValid(run.BatchPrivacy.Final) {
		return true
	}
	// A relevant side already reports missing evidence in its own check.
	if !batchPrivacyRelevant(run) {
		addDifference(diffs, "/"+side+"/batch_pipeline_privacy/evidence", "missing_evidence")
	}
	return false
}
