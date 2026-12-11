# Request: web-app pages for Stripe Checkout and portal returns

To: the web owner. From: `gp-37-payments`.

Python serves three static HTML pages as Stripe redirect targets:
- `GET /v1/payments/success` (`backend/routers/payment.py:2680`)
- `GET /v1/payments/cancel` (`payment.py:2694`)
- `GET /v1/payments/portal-return` (`payment.py:2771`)

`success_url`/`cancel_url` are set at `backend/utils/stripe.py:216-217` and `return_url` at `payment.py:2761`, all at `a09850cd62d`. The pages reflect no parameters and run no logic. The mobile webview and desktop detect them by URL.

Ask: three equivalent web pages on a stable path. Give each client's URL-match rule, so the Go checkout and portal (Slice 2) can point Stripe at them. The Python pages are deleted 24 h after the last Python-created session.
