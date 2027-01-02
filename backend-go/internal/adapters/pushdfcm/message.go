package pushdfcm

import (
	"encoding/hex"
	"encoding/json"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// The FCM v1 message utils/notifications.py builds for send_notification(uid, title, body):
// a notification, no data, normal Android priority and one content tag that collapses
// duplicates on Android, iOS and the web. Only the fields Python sets are declared, and
// firebase_admin drops unset ones, so the JSON is the same object Python posts.
type envelope struct {
	Message message `json:"message"`
}

type message struct {
	Token        string       `json:"token"`
	Notification notification `json:"notification"`
	Android      android      `json:"android"`
	APNS         apns         `json:"apns"`
	Webpush      webpush      `json:"webpush"`
}

type notification struct {
	Title string `json:"title"`
	Body  string `json:"body"`
}

type android struct {
	CollapseKey  string     `json:"collapse_key"`
	Priority     string     `json:"priority"`
	Notification androidTag `json:"notification"`
}

type androidTag struct {
	Tag       string `json:"tag"`
	ChannelID string `json:"channel_id"`
}

type apns struct {
	Headers apnsHeaders `json:"headers"`
}

type apnsHeaders struct {
	CollapseID string `json:"apns-collapse-id"`
}

type webpush struct {
	Headers      webpushHeaders      `json:"headers"`
	Notification webpushNotification `json:"notification"`
}

type webpushHeaders struct {
	Topic   string `json:"Topic"`
	Urgency string `json:"Urgency"`
}

type webpushNotification struct {
	Title string `json:"title"`
	Body  string `json:"body"`
	Icon  string `json:"icon"`
}

// tag is _generate_notification_tag without data: the first 16 hex digits of
// md5("uid:title:body"), body already flattened.
func tag(uid, title, body string) string {
	sum := md5sum([]byte(uid + ":" + title + ":" + body))
	return hex.EncodeToString(sum[:])[:16]
}

// newMessage is _build_message(token, tag, Notification(title, body)).
func newMessage(token, tag, title, body string) envelope {
	return envelope{Message: message{
		Token:        token,
		Notification: notification{Title: title, Body: body},
		Android:      android{CollapseKey: tag, Priority: "normal", Notification: androidTag{Tag: tag, ChannelID: "channel"}},
		APNS:         apns{Headers: apnsHeaders{CollapseID: tag}},
		Webpush: webpush{
			Headers:      webpushHeaders{Topic: tag, Urgency: "high"},
			Notification: webpushNotification{Title: title, Body: body, Icon: "/logo.png"},
		},
	}}
}

// result is one device send: firebase_admin's exception code, or "OK". abort marks a
// response firebase_admin's error parser raises on, which fails the whole send_each; its
// code is "ABORTED_PARSE" for the device metric.
type result struct {
	code  string
	abort bool
}

// SendResponse.success requires a non-null name. A truthy non-object raises
// in the SDK constructor and aborts send_each before token cleanup.
func sendResponse(body []byte) result {
	var value any
	if json.Unmarshal(body, &value) != nil {
		return result{code: "UNKNOWN"}
	}
	switch v := value.(type) {
	case map[string]any:
		if v["name"] != nil {
			return result{code: codeOK}
		}
	case []any:
		if len(v) > 0 {
			return result{code: codeAbortedParse, abort: true}
		}
	default:
		if v != "" && pyvalue.FloatOrBool(v) {
			return result{code: codeAbortedParse, abort: true}
		}
	}
	return result{code: "UNKNOWN"}
}

// reminderMessage mirrors _build_message with is_background=True. Android
// receives data only. The client replaces or cancels its local alarm by id.
func reminderMessage(token, key string, data map[string]string) map[string]any {
	return map[string]any{"message": map[string]any{
		"token": token, "data": data,
		"android": map[string]string{"collapse_key": key, "priority": "high"},
		"apns": map[string]any{
			"headers": map[string]string{"apns-collapse-id": key, "apns-priority": "5", "apns-push-type": "background", "apns-topic": "com.friend-app-with-wearable.ios12"},
			"payload": map[string]any{"aps": map[string]int{"content-available": 1}},
		},
		"webpush": map[string]any{
			"headers":      webpushHeaders{Topic: key, Urgency: "high"},
			"notification": map[string]string{"icon": "/logo.png"},
		},
	}}
}
