"""Muro de novedades."""
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import current_user, require_committee
from ..models import Post
from ..schemas import PostIn, PostOut

router = APIRouter(prefix="/api", tags=["muro"])


@router.get("/posts", response_model=list[PostOut], dependencies=[Depends(current_user)])
def list_posts(db: Session = Depends(get_db)):
    return db.scalars(select(Post).order_by(Post.created_at.desc(), Post.id.desc()).limit(30)).all()


@router.post("/committee/posts", response_model=PostOut, status_code=201,
             dependencies=[Depends(require_committee)])
def create_post(data: PostIn, db: Session = Depends(get_db)):
    post = Post(**data.model_dump())
    db.add(post)
    db.commit()
    return post


@router.delete("/committee/posts/{post_id}", status_code=204,
               dependencies=[Depends(require_committee)])
def delete_post(post_id: int, db: Session = Depends(get_db)):
    post = db.get(Post, post_id)
    if post is None:
        raise HTTPException(404, "Publicación no encontrada")
    db.delete(post)
    db.commit()
    return Response(status_code=204)
