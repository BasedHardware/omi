# User notifications API

- `TestRegistrationValidation` covers strict order, required token and the Python scheduler's timezone catalog.
- `TestPreferenceAndScheduleValidation` covers optional fields, explicit false and zero, and FastAPI validation issue types.

TestNotificationRegistration in cmd/apidreplay compares both registration
routes with Python, including ordered retries, legacy migration, timezone
validation, activity and deletion refusal. The replay compares final state.
Ordered registrations commit before legacy migration. Unversioned
registrations write the device after migration, then update the schedule.
These cases do not measure analytics delivery. Record unit user-notifications into
../backend-go/cmd/apidreplay/testdata/user-notifications from backend.
