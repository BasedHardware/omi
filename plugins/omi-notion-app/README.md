# Notion Omi Integration

Manage your Notion workspace through Omi chat - search pages, create content, query databases, and more.

## Features

- **Search** - Find pages and databases in your workspace
- **List Pages** - View recently edited pages
- **Create Pages** - Add new notes and content
- **Update Pages** - Modify titles and archive pages
- **Append Content** - Add text to existing pages
- **List Databases** - See all your databases
- **Query Databases** - View database entries

## Setup

### 1. Create Notion Integration

1. Go to [Notion Integrations](https://www.notion.so/my-integrations)
2. Click "New integration"
3. Fill in the basic information:
   - Name: "Omi Integration"
   - Associated workspace: Select your workspace
4. Under "Capabilities", ensure these are enabled:
   - Read content
   - Update content
   - Insert content
5. Under "OAuth Domain & URIs":
   - Redirect URIs: Add your callback URL (see below)
6. Click "Submit"
7. Copy the **OAuth client ID** and **OAuth client secret**

### 2. Deploy to Railway

1. Create a new project on [Railway](https://railway.app/)
2. Connect your GitHub repo or deploy from this folder
3. Add a **Redis** service to your project
4. Set environment variables:

```
NOTION_CLIENT_ID=your_client_id
NOTION_CLIENT_SECRET=your_client_secret
NOTION_REDIRECT_URI=https://your-app.up.railway.app/auth/notion/callback
```

5. Deploy! Railway will automatically:
   - Install dependencies from `requirements.txt`
   - Start the server using `railway.toml` config
   - Provide `PORT` and `REDIS_URL` environment variables

### 3. Update Notion OAuth Redirect URI

After deployment, update your Notion integration with the actual Railway URL:

```
https://your-app.up.railway.app/auth/notion/callback
```

## Omi App Configuration

When creating/updating the Omi app, use these URLs:

| Field | Value |
|-------|-------|
| **Setup URL** | `https://your-app.up.railway.app/?uid={{uid}}` |
| **Setup Completed URL** | `https://your-app.up.railway.app/setup/notion?uid={{uid}}` |
| **Chat Tools Manifest URL** | `https://your-app.up.railway.app/.well-known/omi-tools.json` |

## API Endpoints

### Chat Tools (POST)

| Endpoint | Description |
|----------|-------------|
| `/tools/search` | Search pages and databases |
| `/tools/list_pages` | List recent pages |
| `/tools/get_page` | Get page details and content |
| `/tools/create_page` | Create a new page |
| `/tools/update_page` | Update page properties |
| `/tools/append_content` | Add content to a page |
| `/tools/list_databases` | List all databases |
| `/tools/query_database` | Query database entries |

### OAuth & Setup (GET)

| Endpoint | Description |
|----------|-------------|
| `/` | Home page / setup UI |
| `/auth/notion?uid=<uid>` | Start OAuth flow |
| `/auth/notion/callback` | OAuth callback |
| `/setup/notion?uid=<uid>&omi_token=<grant>` | Check setup status (needs the status grant Omi sends) |
| `/disconnect?uid=<uid>` (POST) | Disconnect account (needs the settings session opened from Omi) |
| `/health` | Health check |
| `/.well-known/omi-tools.json` | Chat tools manifest |

## Local Development

1. Copy `.env.example` to `.env` and fill in your credentials
2. Set `NOTION_REDIRECT_URI=http://localhost:8080/auth/notion/callback`
3. Add this to your Notion integration's redirect URIs
4. Install dependencies: `pip install -r requirements.txt`
5. Run: `python main.py`

## Environment Variables

| Variable | Description | Required |
|----------|-------------|----------|
| `NOTION_CLIENT_ID` | Notion OAuth Client ID | Yes |
| `NOTION_CLIENT_SECRET` | Notion OAuth Client Secret | Yes |
| `OMI_PLUGIN_APP_ID` | This app's Omi app ID, as registered in the backend's `OMI_PLUGIN_TRANSPORT_JSON` | Yes |
| `OMI_PLUGIN_VERIFY_KEYS` | Environment-specific Ed25519 public keyring from Omi backend Release | Yes |
| `NOTION_REDIRECT_URI` | OAuth callback URL | Yes |
| `PORT` | Server port (default: 8080) | No |
| `REDIS_URL` | Redis connection URL | No (uses file storage if not set) |

## Example Chat Commands

- "Search for meeting notes in Notion"
- "Show my recent Notion pages"
- "Create a new page called Project Ideas"
- "Add 'remember to call John' to my todo page"
- "Show my databases"
- "What's in my Tasks database?"

## Note on Page Permissions

When users connect their Notion workspace, they must grant access to specific pages. The integration can only access pages that users have explicitly shared with it during the OAuth flow.

## Regression tests

Page creation and content appends share a planner for Notion's
[request limits](https://developers.notion.com/reference/request-limits).
Nonblank lines keep their text and order; long lines use multiple rich-text
items, then continuation paragraph blocks when one block cannot fit. Requests
contain at most 100 children and 100 rich-text items per paragraph, with text
chunks bounded to 2000 UTF-16 units without splitting Unicode characters. The
500,000-byte budget includes the exact escaped JSON sent over HTTP, including
the parent and title on page creation. Oversized page properties fail before
any write.

Batches are sent in order. A failed write stops the operation without replaying
earlier requests. The error includes the page ID and confirmed paragraph-block
count (including a page already created), since a failed transport response may
still have committed. Inspect the page before retrying to avoid duplicate text.
The [append response](https://developers.notion.com/reference/patch-block-children)
must have the documented list shape and returned block identities before a
batch is confirmed. A valid paginated response acknowledges the submitted
request, so confirmed counts track accepted request batches rather than the
number of returned results. Malformed responses stop the operation with only
earlier accepted batches included in the error count.

Run `python3 plugins/omi-notion-app/test_main.py` from the repository root.
The hermetic tests import the production module with framework/storage doubles
and exercise `get_page` through its real HTTP helper: failed content retrieval
must return a sanitized tool error retaining the independently retrieved page
metadata (including archive status), while empty and populated successful reads
retain their output. Create/append tests capture the production HTTP bodies to
check text, array, serialized-byte and Unicode boundaries, ordered writes,
small-input compatibility, and partial failures. No live workspace or
credentials are used.

Deployment requires a stable `OMI_PLUGIN_COOKIE_SECRET` and one replay store.
See [Plugin Transport v2](../../backend/docs/plugin-transport.md) for configuration.
