# Firebase connection (desktop debugging)

Use the `/firebase` command if your agent provides it.

Quick connect (from `desktop/macos/`):

```bash
cd ../backend && source venv/bin/activate && python3 -c "
import firebase_admin
from firebase_admin import credentials, firestore, auth
cred = credentials.Certificate('google-credentials.json')
try: firebase_admin.initialize_app(cred)
except ValueError: pass
db = firestore.client()
print('Connected to Firebase: based-hardware')
"
```

## Storage model (moved from `desktop/macos/AGENTS.md`)

- **Firestore** (`based-hardware`): user data, conversations, action items. **Redis**: caching. **Typesense**: search.
- `users/{uid}/conversations` - Has `source` field (omi, desktop, phone, etc.)
- `users/{uid}/action_items` - Tasks (no platform tracking)
- `users/{uid}/fcm_tokens` - Token ID prefix = platform (ios_, android_, macos_)
- `users/{uid}/memories` - Extracted memories

### Known limitations

- Firestore has no collection group indexes for `source`; counting users by platform is a full scan
- Apple Sign-In: Only one Services ID per Firebase project
