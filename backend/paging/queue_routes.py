"""Exact rule and logical-queue pairs the queue-flow publisher may page."""

QUEUE_PUBLISHER = 'grafana-queue-flow'
QUEUE_PUBLISH_PATH = '/v1/publish/' + QUEUE_PUBLISHER
QUEUE_TARGET = 'prod-queue-flow'
QUEUE_PAGE_RECEIVER = 'Omi - Queue flow phone wake'
QUEUE_CONTACT_UID = 'omi-queue-flow-phone-wake'
QUEUE_OWNER_RECEIVER = 'Omi - Goal Pipeline (Telegram)'
QUEUE_PAGE_INSTANCES = {
    'omi-flow-cap-paid-hold-age': ('cap_hold',),
    'omi-flow-no-drain-1-page': ('batch_backlog_release',),
    'omi-flow-no-drain-6-page': ('privacy_late_erasure', 'tasks-account-deletion'),
    'omi-erasure-account-deadline': ('privacy_late_erasure',),
    'omi-staged-transcript-deadline': ('batch_result_ready',),
}
