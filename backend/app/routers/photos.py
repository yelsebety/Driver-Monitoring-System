"""Every account's own picture (shown at the top of the dashboard).

    GET    /me/photo     my picture (image/jpeg), 404 if I have none
    PUT    /me/photo     upload my picture (JPG or PNG, up to 5 MB)
    DELETE /me/photo     remove my picture

Any logged-in account (admin, observer, driver). The picture is cut to a square
around the middle and made small (256 x 256 JPEG, about 15 KB) before it is
saved, so the database stays small. It is only a picture for the account: it
is NOT used for face recognition (that is the admin's face enrollment).
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models import User
from backend.app.routers.auth import get_current_user

router = APIRouter(prefix="/me", tags=["Account picture"])

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
SIZE = 256


def make_square_jpeg(data: bytes) -> bytes:
    """Any JPG / PNG -> a 256 x 256 JPEG. ValueError if it is not a picture."""
    import cv2
    import numpy as np

    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("This file is not a picture. Use a JPG or PNG.")
    h, w = image.shape[:2]
    if min(h, w) < 32:
        raise ValueError("The picture is too small.")
    side = min(h, w)
    top, left = (h - side) // 2, (w - side) // 2
    square = cv2.resize(image[top:top + side, left:left + side], (SIZE, SIZE),
                        interpolation=cv2.INTER_AREA)
    ok, jpeg = cv2.imencode(".jpg", square, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise ValueError("The picture could not be saved.")
    return jpeg.tobytes()


@router.get("/photo", responses={200: {"content": {"image/jpeg": {}}}})
def get_my_photo(current_user: User = Depends(get_current_user)):
    if current_user.photo_updated_at is None or current_user.photo is None:
        raise HTTPException(status_code=404, detail="No picture yet")
    return Response(content=current_user.photo, media_type="image/jpeg",
                    headers={"Cache-Control": "no-store"})


@router.put("/photo", status_code=status.HTTP_204_NO_CONTENT)
async def upload_my_photo(
    file: UploadFile = File(..., description="A JPG or PNG picture, up to 5 MB"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="The picture is larger than 5 MB.")
    try:
        jpeg = make_square_jpeg(data)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    current_user.photo = jpeg
    current_user.photo_updated_at = datetime.now(timezone.utc)
    db.commit()


@router.delete("/photo", status_code=status.HTTP_204_NO_CONTENT)
def delete_my_photo(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    current_user.photo = None
    current_user.photo_updated_at = None
    db.commit()
