"""
chat.py - Request and Response models for the /chat endpoint
"""

from typing import List, Literal, Optional

from pydantic import BaseModel, Field, constr


class ChatMessage(BaseModel):
    role: str = Field(..., description="Message author role: 'user' or 'assistant'")
    content: str = Field(..., description="Message text content")


FitLabel = Literal["Strong Fit", "Caution", "Not Recommended"]
ShortText = constr(strip_whitespace=True, max_length=120)


class FitAssessment(BaseModel):
    """Fit label the website computed from the profile scores (fixed rules)."""

    label: FitLabel = Field(..., description="Fit label shown on the athlete page")
    match_score: Optional[float] = Field(None, ge=0, le=100, description="Brand or campaign Match Score")
    reputation_risk: Optional[str] = Field(None, max_length=40, description="e.g. 'Low Risk'")
    pharma_compliance: Optional[str] = Field(None, max_length=40, description="e.g. 'High Compliance'")
    reasons: List[ShortText] = Field(default_factory=list, max_length=6, description="Why the label was given")


class ChatRequest(BaseModel):
    athlete_id: str = Field(..., description="Unique athlete identifier (UUID)")
    message: str = Field(
        ...,
        max_length=500,
        description="User question or marketing analysis inquiry (maximum 500 characters)",
    )
    chat_history: List[ChatMessage] = Field(
        default_factory=list,
        description="Historical messages in the current session for multi-turn conversational context",
    )
    fit_assessment: Optional[FitAssessment] = Field(
        None,
        description="Fit label from the athlete page; fit questions then use the fixed answer format",
    )


class ChatResponse(BaseModel):
    success: bool = Field(True, description="Indicates request success status")
    athlete_id: str = Field(..., description="Unique athlete identifier (UUID)")
    profile_name: Optional[str] = Field(None, description="Resolved athlete full name")
    answer: str = Field(..., description="Analyst evaluation and strategic recommendations")
    path: str = Field(
        ..., description="Resolution path: profile | web_search | profile_only | off_topic"
    )
    decision: str = Field(
        ..., description="Routing classification: PROFILE | INSUFFICIENT | OFF_TOPIC"
    )
    chat_history: List[ChatMessage] = Field(..., description="Updated conversational history for next turn")
