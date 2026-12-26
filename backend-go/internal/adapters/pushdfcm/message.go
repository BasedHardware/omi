package pushdfcm

import "encoding/hex"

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
	Tag string `json:"tag"`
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
		Android:      android{CollapseKey: tag, Priority: "normal", Notification: androidTag{Tag: tag}},
		APNS:         apns{Headers: apnsHeaders{CollapseID: tag}},
		Webpush: webpush{
			Headers:      webpushHeaders{Topic: tag, Urgency: "high"},
			Notification: webpushNotification{Title: title, Body: body, Icon: "/logo.png"},
		},
	}}
}
