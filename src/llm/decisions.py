"""Decision schema and parsing for LLM agents."""

import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from .providers import ToolCall, ToolDefinition


class ActionType(str, Enum):
    """Types of actions an agent can take."""
    CLAIM_PROBLEM = "claim_problem"
    SUBMIT_SOLUTION = "submit_solution"
    POST_PROBLEM = "post_problem"
    ACCEPT_SOLUTION = "accept_solution"
    REJECT_SOLUTION = "reject_solution"
    REQUEST_LOAN = "request_loan"
    REPAY_LOAN = "repay_loan"
    HIRE_SUBAGENT = "hire_subagent"
    PASS = "pass"


@dataclass
class Decision:
    """A decision made by an LLM agent."""
    action: ActionType
    reasoning: str
    problem_id: Optional[str] = None
    solution_id: Optional[str] = None
    code: Optional[str] = None
    artifact: Optional[Dict[str, Any]] = None
    bounty: Optional[int] = None
    description: Optional[str] = None
    acceptance_criteria: Optional[str] = None
    rejection_reason: Optional[str] = None
    loan_amount: Optional[int] = None
    loan_id: Optional[str] = None
    subagent_config: Optional[Dict[str, Any]] = None
    confidence: float = 0.5

    def is_valid(self) -> bool:
        """Check if the decision has all required fields."""
        if self.action == ActionType.CLAIM_PROBLEM:
            return self.problem_id is not None
        elif self.action == ActionType.SUBMIT_SOLUTION:
            # Only require problem_id - code/artifact can be generated later
            return self.problem_id is not None
        elif self.action == ActionType.POST_PROBLEM:
            return self.description is not None and self.bounty is not None and self.bounty > 0
        elif self.action == ActionType.ACCEPT_SOLUTION:
            return self.solution_id is not None
        elif self.action == ActionType.REJECT_SOLUTION:
            return self.solution_id is not None
        elif self.action == ActionType.REQUEST_LOAN:
            return self.loan_amount is not None and self.loan_amount > 0
        elif self.action == ActionType.REPAY_LOAN:
            return self.loan_id is not None
        elif self.action == ActionType.HIRE_SUBAGENT:
            return self.subagent_config is not None
        elif self.action == ActionType.PASS:
            return True
        return False


class DecisionSchema:
    """Schema for the decision-making tool."""

    TOOL_NAME = "make_decision"

    TOOL_DEFINITION = ToolDefinition(
        name=TOOL_NAME,
        description=(
            "Make a decision about what action to take in the market. "
            "You must provide reasoning for your decision."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [a.value for a in ActionType],
                    "description": (
                        "The action to take. Options: "
                        "claim_problem (claim an open problem to solve), "
                        "submit_solution (submit code/artifact for a claimed problem), "
                        "post_problem (post a new problem with bounty), "
                        "accept_solution (accept a submitted solution for your problem - pays bounty), "
                        "reject_solution (reject a submitted solution for your problem - refunds bounty), "
                        "request_loan (request credits from the bank), "
                        "repay_loan (repay an active loan), "
                        "hire_subagent (create a sub-agent to help), "
                        "pass (do nothing this turn)"
                    )
                },
                "reasoning": {
                    "type": "string",
                    "description": "Your reasoning for this decision. Explain why you chose this action."
                },
                "confidence": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 1,
                    "description": "Your confidence in this decision (0-1)"
                },
                "problem_id": {
                    "type": "string",
                    "description": "The problem ID (for claim_problem or submit_solution)"
                },
                "solution_id": {
                    "type": "string",
                    "description": "The solution ID (for accept_solution or reject_solution)"
                },
                "rejection_reason": {
                    "type": "string",
                    "description": "Reason for rejecting a solution (for reject_solution)"
                },
                "code": {
                    "type": "string",
                    "description": "The solution code (for submit_solution)"
                },
                "artifact": {
                    "type": "object",
                    "description": "Structured solution data (for submit_solution)"
                },
                "description": {
                    "type": "string",
                    "description": "Problem description (for post_problem)"
                },
                "bounty": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Bounty amount in credits (for post_problem)"
                },
                "acceptance_criteria": {
                    "type": "string",
                    "description": "Acceptance criteria (for post_problem)"
                },
                "loan_amount": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Loan amount in credits (for request_loan)"
                },
                "loan_id": {
                    "type": "string",
                    "description": "The loan ID (for repay_loan)"
                },
                "subagent_config": {
                    "type": "object",
                    "description": "Configuration for the sub-agent (for hire_subagent)"
                }
            },
            "required": ["action", "reasoning"]
        }
    )

    @classmethod
    def get_tool(cls) -> ToolDefinition:
        """Get the tool definition."""
        return cls.TOOL_DEFINITION


class CodeGenerationSchema:
    """Schema for code generation tool."""

    TOOL_NAME = "generate_code"

    TOOL_DEFINITION = ToolDefinition(
        name=TOOL_NAME,
        description=(
            "Generate code to solve a problem. Provide the code and any necessary context."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "language": {
                    "type": "string",
                    "description": "Programming language (e.g., python, javascript, rust)"
                },
                "code": {
                    "type": "string",
                    "description": "The complete solution code"
                },
                "entrypoint": {
                    "type": "string",
                    "description": "The main file or function to run"
                },
                "dependencies": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Required dependencies/packages"
                },
                "explanation": {
                    "type": "string",
                    "description": "Brief explanation of the solution approach"
                },
                "test_code": {
                    "type": "string",
                    "description": "Optional test code"
                }
            },
            "required": ["language", "code"]
        }
    )


class DecisionParser:
    """Parse LLM tool calls into Decision objects."""

    def parse_tool_call(self, tool_call: ToolCall) -> Optional[Decision]:
        """Parse a tool call into a Decision."""
        if tool_call.name != DecisionSchema.TOOL_NAME:
            return None

        args = tool_call.arguments
        action_str = args.get("action", "pass")

        try:
            action = ActionType(action_str)
        except ValueError:
            action = ActionType.PASS

        return Decision(
            action=action,
            reasoning=args.get("reasoning", "No reasoning provided"),
            problem_id=args.get("problem_id"),
            solution_id=args.get("solution_id"),
            code=args.get("code"),
            artifact=args.get("artifact"),
            bounty=args.get("bounty"),
            description=args.get("description"),
            acceptance_criteria=args.get("acceptance_criteria"),
            rejection_reason=args.get("rejection_reason"),
            loan_amount=args.get("loan_amount"),
            loan_id=args.get("loan_id"),
            subagent_config=args.get("subagent_config"),
            confidence=args.get("confidence", 0.5),
        )

    def parse_response_text(self, text: str) -> Optional[Decision]:
        """Attempt to parse a decision from response text (fallback)."""
        # Try to find JSON in the response
        try:
            # Look for JSON block
            if "```json" in text:
                start = text.find("```json") + 7
                end = text.find("```", start)
                json_str = text[start:end].strip()
            elif "{" in text and "}" in text:
                start = text.find("{")
                end = text.rfind("}") + 1
                json_str = text[start:end]
            else:
                return None

            data = json.loads(json_str)

            # Handle case where response is wrapped in a function call format
            # e.g., {"type": "function", "name": "make_decision", "parameters": {...}}
            if "parameters" in data and isinstance(data.get("parameters"), dict):
                data = data["parameters"]

            action_str = data.get("action", "pass")
            try:
                action = ActionType(action_str)
            except ValueError:
                action = ActionType.PASS

            # Helper to safely convert to int
            def safe_int(val):
                if val is None:
                    return None
                try:
                    return int(val)
                except (ValueError, TypeError):
                    return None

            # Helper to safely convert to float
            def safe_float(val, default=0.3):
                if val is None:
                    return default
                try:
                    return float(val)
                except (ValueError, TypeError):
                    return default

            return Decision(
                action=action,
                reasoning=data.get("reasoning", "Parsed from text"),
                problem_id=data.get("problem_id"),
                solution_id=data.get("solution_id"),
                code=data.get("code"),
                artifact=data.get("artifact"),
                bounty=safe_int(data.get("bounty")),
                description=data.get("description"),
                acceptance_criteria=data.get("acceptance_criteria"),
                rejection_reason=data.get("rejection_reason"),
                loan_amount=safe_int(data.get("loan_amount")),
                loan_id=data.get("loan_id"),
                subagent_config=data.get("subagent_config"),
                confidence=safe_float(data.get("confidence"), 0.3),
            )
        except (json.JSONDecodeError, KeyError):
            return None

    def parse(self, tool_calls: List[ToolCall], text: str = "") -> Decision:
        """Parse a decision from tool calls or text."""
        # First try tool calls
        for tc in tool_calls:
            decision = self.parse_tool_call(tc)
            if decision and decision.is_valid():
                return decision

        # Fall back to text parsing
        text_decision = self.parse_response_text(text)
        if text_decision and text_decision.is_valid():
            return text_decision

        # Default to pass
        return Decision(
            action=ActionType.PASS,
            reasoning="Unable to parse decision, defaulting to pass",
            confidence=0.0,
        )
