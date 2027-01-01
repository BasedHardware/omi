// Who answers the pendant button, as the server sees it. The generated wire DTOs own the fields.
import 'package:omi/backend/schema/gen/api_keys_wire.g.dart' as wire;

/// `leadAgentKeyId` is the id of an MCP key, or a hosted agent's `id` (`agent:chatgpt`). Null while Omi answers.
typedef LeadAgentStatus = wire.GeneratedLeadAgentResponse;

/// ChatGPT or Claude; `ready` once a chat or routine of the person's takes the button.
typedef HostedAgentStatus = wire.GeneratedHostedAgent;

/// The words the person sends to a hosted agent, and the page to send them from.
typedef ButtonAgentSetup = wire.GeneratedButtonAgentSetup;
