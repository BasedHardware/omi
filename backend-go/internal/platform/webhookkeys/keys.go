// Package webhookkeys builds the Redis settings keys Python's WebhookType helpers use.
package webhookkeys

// Status returns the key produced by user_webhook_status_db for a WebhookType member.
func Status(uid, webhookType string) string {
	return "users:" + uid + ":developer:webhook_status:WebhookType." + webhookType
}

// Setting returns the key produced by get_user_webhook_db and set_user_webhook_db.
func Setting(uid, webhookType string) string {
	return "users:" + uid + ":developer:webhook:WebhookType." + webhookType
}
