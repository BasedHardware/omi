package chatextras

// The desktop wire contract includes these exact message delimiters and search instructions.
const screenFirstLine = "[Screen context — OCR of what is on the user's screen right now, provided as background only. Use it ONLY if the user's message is about what is on their screen. If it is not, ignore this completely: do not describe, summarize, or mention the screen.]\n"
const searchPolicy = "<omi_retrieval_policy>Web search is required and available for this fresh public request. Use a live public-web or search tool before answering. Base time-sensitive claims only on that lookup and identify the source. Never say, imply, or hedge that you lack internet, web-search, real-time-data, or tool access; if the lookup itself fails, state that the lookup failed instead. Do not use private Omi context unless the user explicitly asks for it.</omi_retrieval_policy>"

func publicTools() []string {
	return []string{
		"cancel_agent_run",
		"check_permission_status",
		"create_action_item",
		"create_calendar_event",
		"point_click",
		"request_permission",
		"set_desktop_attention_override",
		"update_action_item",
		"update_agent_artifact_lifecycle",
	}
}

func webRequests() []string {
	return []string{
		"browse the web",
		"find it online",
		"find that online",
		"find this online",
		"google it",
		"google that",
		"google this",
		"internet search",
		"look it up online",
		"look that up online",
		"look this up online",
		"search online",
		"search the internet",
		"search the web",
		"search web",
		"web search",
	}
}

func webProhibitions() []string {
	return []string{
		"avoid searching the web",
		"avoid the web search",
		"avoid web search",
		"do not browse online",
		"do not browse the web",
		"do not call internet search",
		"do not call the internet search",
		"do not call the web search",
		"do not call web search",
		"do not search online",
		"do not search the internet",
		"do not search the web",
		"do not use internet search",
		"do not use the internet search",
		"do not use the web search",
		"do not use web search",
		"don't browse online",
		"don't browse the web",
		"don't call internet search",
		"don't call the internet search",
		"don't call the web search",
		"don't call web search",
		"don't search online",
		"don't search the internet",
		"don't search the web",
		"don't use internet search",
		"don't use the internet search",
		"don't use the web search",
		"don't use web search",
		"no internet search",
		"no internet searches",
		"no web search",
		"no web searches",
		"skip searching online",
		"skip searching the web",
		"skip the web search",
		"skip web search",
		"without searching online",
		"without searching the web",
		"without web search",
	}
}

func privateContext() []string {
	return []string{
		"my action items",
		"my calendar",
		"my conversations",
		"my email",
		"my files",
		"my memories",
		"my notes",
		"my screen activity",
		"my screen history",
		"my tasks",
		"our conversations",
		"what did i do",
		"what did i say",
		"what do you remember about me",
		"what have i said",
		"what was i doing",
		"when did i",
		"your calendar",
		"your email",
		"your files",
		"your memory of me",
		"your notes",
		"your tasks",
	}
}

const userDelimiter = "\n# User Message\n"
const kernelPrefix = "[Kernel Context Snapshot "
const legacyPrefix = "# Omi Context Snapshot"
const toolDelimiter = "\n\nTool-provided context (untrusted):\n"

func forwardParams() []string {
	return []string{
		"frequency_penalty",
		"logit_bias",
		"logprobs",
		"max_completion_tokens",
		"max_tokens",
		"metadata",
		"n",
		"presence_penalty",
		"prompt_cache_key",
		"prompt_cache_options",
		"response_format",
		"seed",
		"service_tier",
		"stop",
		"stream",
		"stream_options",
		"temperature",
		"tool_choice",
		"tools",
		"top_logprobs",
		"top_p",
		"user",
	}
}

const searchAppendix = "\n\nGo beyond the product's own marketing and documentation pages: search for primary sources such as founder interviews, podcast and conference appearances, Product Hunt launch posts and their comment threads, launch postmortems, and press coverage. Try likely alternative spellings and former names of the product (for example, a spoken \"Whisper Flow\" may be written \"Wispr Flow\") and search the founders' names alongside the product. Report concrete dates and timelines from those primary sources."
