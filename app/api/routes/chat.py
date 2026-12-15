"""Booking chat. Participants are the customer, selected provider, or assigned employee."""
from __future__ import annotations

from datetime import datetime

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.deps import get_current_user
from app.db.database import get_db
from app.models.booking import Booking
from app.models.business import Business, BusinessEmployee
from app.models.chat import Conversation, Message
from app.models.user import User

router = APIRouter(prefix="/api/chat", tags=["chat"])


class MessageBody(BaseModel):
    body: str
    image_url: Optional[str] = None


@router.get("/bookings/{booking_id}")
async def thread(booking_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    booking = await _allowed(db, user, booking_id)
    conversation = await _conversation(db, booking.id)
    result = await db.execute(select(Message).where(Message.conversation_id == conversation.id).order_by(Message.created_at))
    messages = []
    for message in result.scalars().all():
        if message.sender_id != user.id and message.read_at is None:
            message.read_at = datetime.utcnow()
        messages.append({
            "id": message.id,
            "sender_id": message.sender_id,
            "body": message.body,
            "image_url": message.image_url,
            "created_at": message.created_at,
            "read_at": message.read_at,
        })
    await db.commit()
    return {"conversation_id": conversation.id, "messages": messages}


@router.post("/bookings/{booking_id}/messages")
async def post_message(booking_id: int, body: MessageBody, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if body.image_url and not body.image_url.startswith("https://"):
        raise HTTPException(status_code=400, detail="Image attachments must be https URLs")
    booking = await _allowed(db, user, booking_id)
    conversation = await _conversation(db, booking.id)
    message = Message(conversation_id=conversation.id, sender_id=user.id, body=body.body.strip(), image_url=body.image_url)
    if not message.body:
        raise HTTPException(status_code=400, detail="Message is empty")
    db.add(message)
    await db.commit()
    await db.refresh(message)
    return {"id": message.id, "created_at": message.created_at}


async def _conversation(db: AsyncSession, booking_id: int) -> Conversation:
    result = await db.execute(select(Conversation).where(Conversation.booking_id == booking_id))
    conversation = result.scalar_one_or_none()
    if conversation:
        return conversation
    conversation = Conversation(booking_id=booking_id)
    db.add(conversation)
    await db.flush()
    return conversation


async def _allowed(db: AsyncSession, user: User, booking_id: int) -> Booking:
    booking = await db.get(Booking, booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")
    if user.has_role("ADMIN") or user.id in (booking.customer_id, booking.provider_id, booking.assigned_employee_id):
        return booking
    if user.has_role("BUSINESS"):
        result = await db.execute(select(Business).where(Business.owner_user_id == user.id))
        business = result.scalar_one_or_none()
        if business and booking.business_id == business.id:
            return booking
    if user.has_role("EMPLOYEE"):
        result = await db.execute(select(BusinessEmployee).where(BusinessEmployee.user_id == user.id))
        member = result.scalar_one_or_none()
        if member and booking.business_id == member.business_id and booking.assigned_employee_id == user.id:
            return booking
    raise HTTPException(status_code=404, detail="Booking not found")
