# HTML responses use the raw body API

Round 11 shipped `apix.Output.Raw` and `apix.Output.Reason`. The
authorize refusal and callback page both send complete HTML bodies
through the raw field. The 400 expired-link page reports
`legacy_client_page`.
