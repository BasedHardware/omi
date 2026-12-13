/// Which detail reads say "the reader opened this conversation" (SCA-6157 C, PR D #27016).
///
/// `GET /v1/conversations/{id}` with `X-Omi-Recording-Detail: 1` is an explicit open. The server
/// already reads this header to gate paid first-open work (the v3 summary stream promotes its LLM
/// pass only for it), and the idle backlog lane's first-open full processing keys on it too. Only a
/// detail page opening or refreshing what the reader is looking at sends it. Background, prefetch,
/// recovery and after-exit reads never do, so they cannot claim first-open processing.
const recordingDetailOpenHeader = 'X-Omi-Recording-Detail';

/// Headers for a conversation detail read: the open mark only when [userOpen].
Map<String, String> conversationDetailHeaders({required bool userOpen}) =>
    userOpen ? const {recordingDetailOpenHeader: '1'} : const {};
