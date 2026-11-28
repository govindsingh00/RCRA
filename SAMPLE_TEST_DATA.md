# Sample test data

Paste each row into the New Analysis form. "Expected" values come from real runs with Ollama turned off;
results from live GitHub repositories can change slightly when those projects change.

## Should succeed

| # | Repository URL | Old requirement | New requirement | Expected |
|---|---|---|---|---|
| 1 | `demo://college-payment-demo` | Use Razorpay for payment processing. | Replace Razorpay with Stripe for payment processing. | Very High risk (86), impact 72, 12 files; top file `app/payment.py` |
| 2 | `demo://college-payment-demo` | Send order confirmation emails using SMTP. | Send order confirmation emails using SendGrid. | Low risk (26), 3 files; top file `app/notifications.py` |
| 3 | `https://github.com/pallets/flask` | Render HTML pages with Jinja2 templates. | Replace Jinja2 with Mako for rendering templates. | High risk (61), impact 75, 21 files; includes `src/flask/templating.py` |
| 4 | `https://github.com/psf/requests` | Use urllib3 for HTTP connection pooling. | Replace urllib3 with httpx for HTTP connections. | High risk (70), impact 80, 30 files; includes `src/requests/adapters.py` |
| 5 | `https://github.com/expressjs/express` (JavaScript) | Use the debug package for logging. | Replace debug with winston for structured logging. | High risk (68), 8 files; top file `lib/application.js` |
| 6 | `https://github.com/sindresorhus/ky` (TypeScript) | Make HTTP requests with the fetch API. | Replace fetch with axios for HTTP requests. | Low risk (37), impact 56, 87 files |
| 7 | `https://github.com/pallets/flask` | Use Razorpay for payment processing. | Replace Razorpay with Stripe for payment processing. | No matches: Minimal risk (0), 0 files |

## Should show an error

| # | Repository URL | Old requirement | New requirement | Expected message |
|---|---|---|---|---|
| 8 | `https://gitlab.com/a/b` | Use MySQL database. | Use PostgreSQL database. | Only public repositories hosted on github.com are supported |
| 9 | `C:\Users\me\repo` | Use MySQL database. | Use PostgreSQL database. | The repository URL is not valid |
| 10 | `https://github.com/govindsingh00/this-repo-does-not-exist-xyz` | Use MySQL database. | Use PostgreSQL database. | Repository not found (progress page shows the failure) |
| 11 | `https://github.com/pallets/flask` | *(empty)* | Use PostgreSQL database. | Old Requirement is required |
| 12 | `https://github.com/pallets/flask` | Use MySQL database. | Use MySQL database. | Requirements are identical, so there is no change to analyse |
| 13 | `https://github.com/pallets/flask` | ok | Use PostgreSQL database. | Please describe the requirement in at least a few words |
