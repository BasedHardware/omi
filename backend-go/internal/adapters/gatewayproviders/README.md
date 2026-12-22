# gatewayproviders

Calls OpenAI-compatible providers for the LLM gateway unit (`Providers` port): one HTTP
request per attempt to `<base>/chat/completions` or `<base>/embeddings`. The binary supplies
the HTTP client and so the dial policy. `providertest` is a scripted fake provider on
loopback that counts calls.

| Rule | Test |
| --- | --- |
| A request is sent once, byte-faithful, with the deployment's key | `TestASuccessfulCallSendsTheRequestOnceWithTheDeploymentKey` |
| An error status becomes a closed failure class from a bounded preview; provider text is dropped; Retry-After is kept; a redirect is never followed | `TestAProviderErrorBecomesAClassAndItsTextIsDropped` |
| No usable key, an unwired provider, a body over the bound or an attempt past its deadline never yields a result; a BYOK request never spends the deployment key | `TestACallWithNoUsableKeyOrPastItsBoundsNeverSpends` |

Only the OpenAI-compatible wire is here. Anthropic, Vertex, streaming and images are not ported.
