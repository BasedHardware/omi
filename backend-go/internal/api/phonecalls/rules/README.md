# phone-calls rules

Pure decisions of the phone-calls unit. They import only the standard library and are called
by the handlers and, inside a write transaction, by `internal/adapters/phonecallstore`.

Known-answer values in the tests were produced by the Python the unit ports (`re`,
`datetime.isoformat`, FastAPI's validator) and by the Twilio SDK (twilio 9.5.0), run offline.

| Rule | Test |
| --- | --- |
| A number is stripped as Python's `str.strip` strips it | `TestStripRemovesWhatPythonsStripRemoves` |
| E.164 is a plus, a non-zero ASCII digit and 1 to 14 more decimal digits, as Python's pattern matches a `str` | `TestIsE164IsAPlusANonZeroDigitAndOneToFourteenMoreDigits` |
| A dialled number loses whitespace, hyphens, parentheses and dots | `TestCleanDropsWhitespaceHyphensParenthesesAndDots` |
| The caller is the SDK identity without `client:` | `TestIdentityIsTheCallerWithoutTheClientPrefix` |
| A number's countries are those sharing the first matching dial prefix | `TestCountriesAreThoseSharingTheFirstMatchingDialPrefix` |
| The stored override replaces only the known fields of the plan's own profile; null clears a limit | `TestEffectiveOverlaysOnlyTheKnownFieldsOfThePlansOwnProfile` |
| An override of the wrong type is refused, not compared | `TestEffectiveRefusesAnOverrideOfTheWrongType` |
| The gate admits paid plans and free plans with calls left; a zero limit means paid only, a used-up limit means exhausted | `TestTheGateAdmitsPaidPlansAndFreePlansWithCallsLeft` |
| A destination is allowed on a paid plan, with no allowlist, or when its prefix belongs to an allowed country | `TestADestinationIsAllowedOnPaidPlansAndInsideAFreePlansAllowlist` |
| Only a free plan with a finite limit reserves, and a slot is kept only within the limit | `TestOnlyAFreePlanWithAFiniteLimitReservesAndASlotIsKeptOnlyWithinTheLimit` |
| A dialled call's time limit is the plan's positive maximum, else none | `TestTheTimeLimitIsThePlansPositiveMaximumOrNone` |
| The month's counter key and its reset follow the UTC month | `TestTheMonthsCounterKeyAndResetFollowTheUTCMonth` |
| A verify places one call per operation: a missing or expired claim is replaced, another user's live claim holds, the same operation is replayed or held | `TestBeginPlacesOneCallPerOperationAndHoldsANumberForItsClaimant` |
| Only the user whose call was accepted completes a verification, and only within 300 s; an expired or undated row is deleted by whoever reads it | `TestStandLetsOnlyTheUserWhoseCallWasAcceptedCompleteWithinTheTTL` |
| Only the operation that wrote a claim records its result or withdraws it | `TestOnlyTheOperationThatWroteAClaimOwnsIt` |
| Stored times are Python's `isoformat`; a stored time without an offset is UTC; text that is not a time dates nothing | `TestISOTimeIsPythonsIsoformatAndParseReadsItBack` |
| A record takes its owner's level; a missing, empty or non-text level is enhanced; only enhanced seals | `TestARecordTakesItsOwnersLevelAndOnlyEnhancedSeals` |
| An enhanced record stores no friendly name | `TestAnEnhancedRecordStoresNoFriendlyName` |
| An owner's record of a number is found by its hash first, then by the plain number | `TestFindPrefersAHashMatchThenThePlainNumber` |
| The primary number is the first marked primary, else the first; a new record is primary only when it is the first | `TestThePrimaryIsTheFirstMarkedElseTheFirst` |
| The TwiML is byte for byte what the Twilio SDK writes | `TestTheTwiMLIsWhatTheTwilioSDKWrites` |
| A form keeps a repeated field's last value and decodes plus and percent | `TestAFormKeepsTheLastValueOfAFieldAndDecodesPlusAndPercent` |
| A number request is an object with a string `phone_number`; each refusal has FastAPI's type and location | `TestANumberRequestIsAnObjectWithAStringPhoneNumber` |

Two places where the rules are narrower than Python, neither reachable from what either
runtime writes: `ParseISOTime` reads the extended ISO form only (Python 3.11 also reads the
basic form `20261210T213849`), and `Form` splits fields on `&` only (python-multipart also
accepts `;`).
