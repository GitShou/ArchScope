"""Authentication preflight for an explicit interactive AWS target."""

import asyncio

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from .aws_cli import ProfileError, verify_profile
from .investigate import Progress


class ProfileTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    profile: str
    account: str
    region: str


def profile_failure(exc: ProfileError) -> HTTPException:
    status = 403 if exc.code == "permission_denied" else (504 if exc.code == "timeout" else 422)
    return HTTPException(status, str(exc))


def preflight(target, progress=None):
    # Legacy direct launches may explicitly allow the SDK default. Don't infer
    # a profile, or open a browser, when none has been specified.
    if not target.profile:
        return

    def report(value: str):
        if progress is not None:
            progress.check()
            if validate := getattr(progress, "check_selection", None):
                validate()
            progress.stage = value

    verify_profile(
        target.profile,
        target.account,
        target.region,
        check=getattr(progress, "check", None),
        stage=report,
    )
    if progress is not None:
        progress.check()
        if validate := getattr(progress, "check_selection", None):
            validate()
        progress.stage = "AWS 構成取得"


async def until_disconnect(request: Request, operation):
    # These short-lived requests must not share the project's analysis progress
    # or interrupt a login pending in a different browser tab.
    progress = Progress()

    async def watch():
        while (await request.receive())["type"] != "http.disconnect":
            pass
        progress.cancel.set()

    watcher = asyncio.create_task(watch())
    try:
        result = await asyncio.to_thread(operation, progress)
        progress.check()
        return result
    except ProfileError as exc:
        raise profile_failure(exc) from None
    except InterruptedError:
        raise HTTPException(409, "AWS への問い合わせを中断しました") from None
    finally:
        progress.cancel.set()
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


def register(app: FastAPI):
    @app.post("/api/aws/profile-check")
    async def manual(target: ProfileTarget, request: Request):
        def verify(progress):
            return verify_profile(
                target.profile, target.account, target.region, check=progress.check
            )

        renewed = await until_disconnect(request, verify)
        return {
            "renewed": renewed,
            "message": ("SSO ログインが完了しました。" if renewed else "")
            + "AWS CLI の STS で指定アカウントとの一致を確認しました。各サービスの読み取り権限は未確認です。",
        }
