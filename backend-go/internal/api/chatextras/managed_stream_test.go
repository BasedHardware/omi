package chatextras

import "testing"

func TestUsageAcrossReads(t *testing.T) {
	const wire = ": keepalive\n\ndata: {\"usage\":\ndata: {\"prompt_tokens\":9}}\n\ndata: {\"usage\":{}}\n\n"
	for i := 0; i <= len(wire); i++ {
		var meter streamUsage
		reports := 0
		for _, chunk := range []string{wire[:i], wire[i:]} {
			usage, found, err := meter.observe([]byte(chunk))
			if err != nil {
				t.Fatal(err)
			}
			if found {
				reports++
				if n, err := tokenCount(usage["prompt_tokens"]); err != nil || n != 9 {
					t.Fatalf("split %d: %v", i, usage)
				}
			}
		}
		if reports != 1 {
			t.Fatalf("split %d: %d reports", i, reports)
		}
	}
}
