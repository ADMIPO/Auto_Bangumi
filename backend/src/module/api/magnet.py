"""磁链解析任务流 API（个人定制功能）。

POST   /magnet/analysis        提交磁链，返回任务 id
GET    /magnet/jobs            列出所有解析任务（前端右下角状态条轮询）
POST   /magnet/confirm         对就绪任务执行动作（new/complete/replace）
DELETE /magnet/job/{job_id}    移除任务（解析中/就绪的同时清理 qB 种子）
POST   /magnet/rss-collect     带替换/补全语义的整季 RSS 收集
"""

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from module.manager import magnet
from module.models import Bangumi
from module.security.api import get_current_user

router = APIRouter(prefix="/magnet", tags=["magnet"])


class MagnetRequest(BaseModel):
    magnet: str


class ConfirmRequest(BaseModel):
    job_id: str
    action: str  # new | complete | replace


class RssCollectRequest(BaseModel):
    data: Bangumi
    action: str  # new | complete | replace


@router.post(path="/analysis", dependencies=[Depends(get_current_user)])
async def submit_magnet(req: MagnetRequest):
    job = magnet.submit(req.magnet.strip())
    if job is None:
        return JSONResponse(
            status_code=406,
            content={"msg_en": "Invalid magnet link.", "msg_zh": "无效的磁力链接。"},
        )
    return {"job_id": job.id, "status": job.status}


@router.get(path="/jobs", dependencies=[Depends(get_current_user)])
async def list_jobs():
    return magnet.list_jobs()


@router.post(path="/confirm", dependencies=[Depends(get_current_user)])
async def confirm(req: ConfirmRequest):
    ok, msg = await magnet.confirm(req.job_id, req.action)
    return JSONResponse(
        status_code=200 if ok else 406,
        content={"msg_en": msg, "msg_zh": msg},
    )


@router.delete(path="/job/{job_id}", dependencies=[Depends(get_current_user)])
async def dismiss(job_id: str):
    removed = await magnet.dismiss(job_id)
    return JSONResponse(
        status_code=200 if removed else 404,
        content={
            "msg_en": "Removed." if removed else "Job not found.",
            "msg_zh": "已移除。" if removed else "任务不存在。",
        },
    )


@router.post(path="/rss-collect", dependencies=[Depends(get_current_user)])
async def rss_collect(req: RssCollectRequest):
    ok, msg = await magnet.rss_collect_with_action(req.data, req.action)
    return JSONResponse(
        status_code=200 if ok else 406,
        content={"msg_en": msg, "msg_zh": msg},
    )


@router.post(path="/rss-conflict", dependencies=[Depends(get_current_user)])
async def rss_conflict(data: Bangumi):
    """整季 RSS 收集前的冲突预检：返回冲突信息或 null。"""
    conflict = magnet.find_conflict(data, "", [])
    return {"conflict": conflict}
