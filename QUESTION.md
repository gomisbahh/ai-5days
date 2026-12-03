
To get started, use the shortcut "⌘ + Shift + V" to preview the markdown. Alternatively, click on the preview button on the top right corner.

## Question 
what is this extension ?

### Code Snippets

[app/checkout_web.py#L144](app/checkout_web.py#L144)	
````python

def _verify_csrf_token(request: Request, submitted_token: str) -> bool:
    cookie_val = (
        request.cookies.get("__Host-checkout_csrf")
        or request.cookies.get("checkout_csrf")
        or ""
    )
    if not cookie_val and os.getenv("GOOGLE_CLOUD_AGENT_ENGINE_ID", "").strip():
        cookie_val = (request.headers.get("x-proxy-checkout-csrf") or "").strip()
    if not cookie_val or not submitted_token:
        return False
    return hmac.compare_digest(
        cookie_val.encode("utf-8"),
        submitted_token.encode("utf-8"),
    )

````

### Terminal Output
````bash

````
	