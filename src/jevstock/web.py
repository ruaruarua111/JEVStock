"""Serve the browser shell immediately; forward business requests without exposing its token."""

from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import Settings


def create_web_app(config: Settings) -> FastAPI:
    assets = config.root / "frontend"
    endpoint = config.business_url.rstrip("/")
    if urlsplit(endpoint).hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("本地网页只代理回环地址的业务服务")

    @asynccontextmanager
    async def lifespan(app):
        async with httpx.AsyncClient(trust_env=False, timeout=60) as client:
            app.state.client = client
            yield

    app = FastAPI(title="JEVStock web", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])

    @app.middleware("http")
    async def asset_versions(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/assets/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/")
    def index():
        # HTML 不等待数据或模型。浏览器按区域请求接口，导航不再触发 Python 整页重跑。
        return FileResponse(assets / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/health")
    @app.get("/_stcore/health")
    def health():
        return Response("ok", media_type="text/plain")

    @app.api_route("/api/v1/{path:path}", methods=["GET", "POST"])
    async def proxy(path: str, request: Request):
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"error": {"message": "网页请求必须来自本机同一来源"}}, 403)
        if request.method == "POST":
            origin = request.headers.get("origin")
            expected = f"{request.url.scheme}://{request.url.netloc}"
            if (origin and origin != expected) or request.headers.get("x-jevstock-client") != "web":
                return JSONResponse({"error": {"message": "写入需要本机网页的同源请求"}}, 403)
            length = request.headers.get("content-length", "")
            if not length.isdecimal() or int(length) > 40 * 1024 * 1024:
                return JSONResponse({"error": {"message": "请求超过 40 MB 或缺少长度"}}, 413)
        if ".." in path.split("/"):
            return JSONResponse({"error": {"message": "接口路径无效"}}, 400)
        try:
            response = await request.app.state.client.request(
                request.method,
                endpoint + "/" + path,
                params=request.query_params,
                content=await request.body(),
                headers={"Authorization": f"Bearer {config.token}", "Content-Type": "application/json"},
            )
        except (httpx.HTTPError, RuntimeError):
            return JSONResponse(
                {
                    "error": {
                        "code": "api_offline",
                        "message": "业务服务尚未连接，请启动 8000 业务 API 后重试",
                    }
                },
                503,
            )
        return Response(
            response.content,
            response.status_code,
            media_type="application/json",
            headers={"Cache-Control": "no-store"},
        )

    app.mount("/assets", StaticFiles(directory=assets), name="assets")
    return app
