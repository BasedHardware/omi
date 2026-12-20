package rules

// ValidTopic reports whether a topic is one of the fixed trend items
// (backend/models/trend.py valid_items). testdata/trend_items.json is that set, written by
// testdata/gen_vectors.py; TestValidTopicIsExactlyPythonsValidItems compares the two.
func ValidTopic(topic string) bool {
	switch topic {
	// ceo_options
	case "Elon Musk", "Sundar Pichai", "Satya Nadella", "Jensen Huang", "Andy Jassy", "Ryan Breslow",
		"Henrique Dubugras", "Alexandr Wang", "Tim Cook", "Marc Benioff", "Dylan Field", "Parag Agrawal",
		"Brian Chesky", "Patrick Collison", "Andrew Wilson", "Lisa Su", "Austin Russell", "Sam Altman",
		"Darius Adamczyk", "Shantanu Narayen", "Bob Chapek", "Mark Zuckerberg", "David Zaslav",
		"Mary Barra", "Howard Schultz", "Raj Subramaniam", "Arvind Krishna", "Adam Neumann",
		"Vlad Tenev", "Dara Khosrowshahi", "Fran Horowitz", "Yuanqing Yang", "Frank Slootman",
		"William McDermott", "Anthony Wood", "Roland Busch", "Christian Klein", "Kazuhiro Tsuga",
		"Stéphane Bancel":
		return true
	// company_options
	case "Microsoft", "Nvidia", "Amazon", "Apple", "Tesla", "Salesforce", "Shopify",
		"Google/Alphabet", "SpaceX", "OpenAI", "Brex", "Stripe", "Adobe", "Zoom", "Figma", "Databricks",
		"GitHub", "Luminar", "Airbnb", "Square", "Meta", "Warner Bros. Discovery", "Disney",
		"X (formerly Twitter)", "BP", "Robinhood", "Peloton", "Boeing", "WeWork", "FedEx", "AT&T", "IBM",
		"Frontier Airlines", "Uber", "Juul", "TikTok", "Snapchat", "Nestlé", "Facebook", "GameStop":
		return true
	// software_product_options
	case "Microsoft Copilot", "OpenAI GPT-4", "Slack", "Google Workspace", "Salesforce CRM",
		"Adobe Photoshop", "Datadog", "ServiceNow", "HubSpot", "Notion", "Tableau", "Monday.com",
		"GitHub Copilot", "Asana", "Trello", "Snowflake", "Atlassian Jira", "ZoomInfo",
		"Meta Horizon Worlds", "Oracle", "Evernote", "Google Stadia", "Facebook Workplace",
		"SAP S/4HANA", "IBM Watson", "Quibi", "Kaspersky", "Palantir", "Clubhouse", "Slack Threads",
		"TikTok’s Creator Tools", "Samsung Bixby", "Salesforce Marketing Cloud", "Microsoft Teams",
		"Intel AI Suite", "Uber Driver App":
		return true
	// hardware_product_options
	case "Tesla Cybertruck", "iPhone 16", "MacBook Pro", "Nvidia RTX 5090", "SpaceX Starship",
		"Amazon Echo", "Sony PlayStation 6", "Microsoft Surface Pro 10", "Dyson V16", "Luminar LiDAR",
		"DJI Mavic 3", "Apple Vision Pro", "Google Pixel 9", "Framework Laptop", "Oculus Quest 4",
		"Logitech G Pro X", "Samsung Galaxy Fold 4", "Fitbit Charge 6", "Apple Watch 9", "Lumix S5 II":
		return true
	// ai_product_options
	case "OpenAI GPT-5", "Google DeepMind", "Nvidia Omniverse", "Tesla FSD", "Amazon Alexa",
		"Salesforce Einstein", "Palantir Foundry", "Scale AI", "Grammarly AI", "MidJourney",
		"Hugging Face", "Runway Gen-2", "Anthropic Claude 2", "Cohere", "Databricks AI",
		"Hugging Face Transformers", "Notion AI", "Synthesia", "Jasper AI", "Meta AI", "Clearview AI",
		"Facebook AI", "Google Duplex", "Twitter AI moderation", "Microsoft Tay", "Replika", "Clear AI",
		"TikTok AI", "Robinhood AI Trading", "Meta Horizon AI", "Ring AI", "Uber AI", "Watson Health",
		"ChatGPT clones", "Tinder AI", "Zoom AI transcription", "Salesforce AI":
		return true
	}
	return false
}
