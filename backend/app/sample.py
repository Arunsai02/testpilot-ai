"""Bundled buggy sample target so the demo is fully self-contained.

Seeded bugs (the eval ground truth):
  B1 broken link        — home links to /sample-app/missing-page (404)
  B2 console error      — home page script throws a JS error on load
  B3 form validation    — signup accepts an invalid email address
  B4 API 500            — GET /sample-api/orders/{id} returns 500, spec says 404
  B5 wrong schema       — GET /sample-api/products returns price as string, spec says number
  B6 missing auth       — GET /sample-api/admin/users returns 200 without a token, spec requires auth
  B7 missing alt text   — product image has no alt attribute
"""
from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse

router = APIRouter(tags=["sample"])

SEEDED_BUGS = [
    {"id": "B1", "title": "Broken link to /sample-app/missing-page", "kind": "ui"},
    {"id": "B2", "title": "JavaScript console error on home page", "kind": "ui"},
    {"id": "B3", "title": "Signup form accepts invalid email", "kind": "ui"},
    {"id": "B4", "title": "GET /sample-api/orders/{id} returns 500 instead of 404", "kind": "api"},
    {"id": "B5", "title": "GET /sample-api/products price is string, spec says number", "kind": "api"},
    {"id": "B6", "title": "GET /sample-api/admin/users accessible without auth", "kind": "api"},
    {"id": "B7", "title": "Product image missing alt text", "kind": "ui"},
]

NAV = """<nav>
<a href="/sample-app/">Home</a> |
<a href="/sample-app/products">Products</a> |
<a href="/sample-app/signup">Sign up</a> |
<a href="/sample-app/missing-page">Old offers page</a>
</nav>"""


def page(title: str, body: str, extra: str = "") -> HTMLResponse:
    return HTMLResponse(
        f"<!doctype html><html><head><title>{title}</title></head>"
        f"<body>{NAV}<h1>{title}</h1>{body}{extra}</body></html>"
    )


@router.get("/sample-app/", response_class=HTMLResponse)
def sample_home():
    # B2: script throws on load (real console error in a browser;
    # the HTTP fallback explorer detects the throwing inline script).
    return page(
        "Sample Shop",
        "<p>Welcome to the bundled buggy demo shop.</p>"
        '<button id="buy">Buy now</button>',
        "<script>throw new Error('SampleShop analytics failed to initialise');</script>",
    )


@router.get("/sample-app/products", response_class=HTMLResponse)
def sample_products():
    # B7: img without alt
    return page(
        "Products",
        '<div class="product"><img src="/sample-app/img/shoe.png">'
        "<h2>Running Shoe</h2><p>Price: 1999</p></div>"
        '<div class="product"><img src="/sample-app/img/hat.png" alt="Hat">'
        "<h2>Hat</h2><p>Price: 499</p></div>",
    )


@router.get("/sample-app/signup", response_class=HTMLResponse)
def sample_signup():
    return page(
        "Sign up",
        """<form method="post" action="/sample-app/signup">
        <label>Email <input type="text" name="email"></label>
        <label>Password <input type="password" name="password"></label>
        <button type="submit">Create account</button></form>""",
    )


@router.post("/sample-app/signup", response_class=HTMLResponse)
def sample_signup_post(email: str = Form(""), password: str = Form("")):
    # B3: no email validation at all
    return page("Sign up", f"<p>Account created for {email}</p>")


@router.get("/sample-app/img/{name}")
def sample_img(name: str):
    # 1x1 transparent PNG
    import base64

    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII="
    )
    from fastapi import Response

    return Response(content=png, media_type="image/png")


# ---------------- Sample API ----------------

PRODUCTS = [
    {"id": 1, "name": "Running Shoe", "price": "1999"},  # B5: price should be a number
    {"id": 2, "name": "Hat", "price": "499"},
]


@router.get("/sample-api/products")
def api_products():
    return {"products": PRODUCTS}


@router.post("/sample-api/products")
async def api_create_product(request: Request):
    body = await request.json()
    if "name" not in body or "price" not in body:
        return JSONResponse({"error": "name and price are required"}, status_code=422)
    if not isinstance(body["price"], (int, float)):
        return JSONResponse({"error": "price must be a number"}, status_code=422)
    return JSONResponse({"id": 3, "name": body["name"], "price": body["price"]}, status_code=201)


@router.get("/sample-api/orders/{order_id}")
def api_order(order_id: int):
    if order_id == 1:
        return {"id": 1, "status": "shipped", "total": 1999}
    # B4: should be 404 per spec
    return JSONResponse({"error": "internal error"}, status_code=500)


@router.get("/sample-api/admin/users")
def api_admin_users():
    # B6: no auth check although the spec requires a bearer token
    return {"users": [{"id": 1, "email": "admin@sampleshop.test"}]}


@router.get("/sample-app/openapi.json")
def sample_openapi(request: Request):
    base = str(request.base_url).rstrip("/")
    return {
        "openapi": "3.0.0",
        "info": {"title": "Sample Shop API", "version": "1.0.0"},
        "servers": [{"url": base}],
        "paths": {
            "/sample-api/products": {
                "get": {
                    "summary": "List products",
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "required": ["products"],
                                        "properties": {
                                            "products": {
                                                "type": "array",
                                                "items": {
                                                    "type": "object",
                                                    "required": ["id", "name", "price"],
                                                    "properties": {
                                                        "id": {"type": "integer"},
                                                        "name": {"type": "string"},
                                                        "price": {"type": "number"},
                                                    },
                                                },
                                            }
                                        },
                                    }
                                }
                            },
                        }
                    },
                },
                "post": {
                    "summary": "Create product",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["name", "price"],
                                    "properties": {
                                        "name": {"type": "string"},
                                        "price": {"type": "number"},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"201": {"description": "Created"}, "422": {"description": "Invalid"}},
                },
            },
            "/sample-api/orders/{order_id}": {
                "get": {
                    "summary": "Get order",
                    "parameters": [
                        {"name": "order_id", "in": "path", "required": True, "schema": {"type": "integer"}}
                    ],
                    "responses": {"200": {"description": "OK"}, "404": {"description": "Not found"}},
                }
            },
            "/sample-api/admin/users": {
                "get": {
                    "summary": "List users (admin)",
                    "security": [{"bearerAuth": []}],
                    "responses": {"200": {"description": "OK"}, "401": {"description": "Unauthorised"}},
                }
            },
        },
        "components": {
            "securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer"}}
        },
    }
