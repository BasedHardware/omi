# Twilio fixtures

Hand-written from the response shapes of Twilio's 2010-04-01 `OutgoingCallerIds` resource as
the Twilio Python SDK (9.5.0) reads them. Nothing here was recorded from Twilio, and every sid,
number and code is synthetic.

| File | Is |
| --- | --- |
| `validation_created.json` | the answer to a validation request: the call Twilio will place and the code to enter |
| `validation_already.json` | error 21450 |
| `caller_ids_one.json` | a list with the number's verified caller id |
| `caller_ids_none.json` | an empty list |
| `not_found.json` | error 20404 |
