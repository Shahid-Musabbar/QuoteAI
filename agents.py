"""
RFP Pricing Multi-Agent System — LangChain starter (single file)
=================================================================

Flow implemented here:
  Mailbox -> RFP Classifier -> Extractor -> Quote & Report MANAGER agent
                                  (tools: ERP | Analyzer | Cash Flow | Target subagents)
          -> human review (pending, actioned by the conversations API)

`run_pricing_workflow` returns a list of step records (agent_name/step_type/input/output)
alongside the final report, so the caller can persist one `Step` row per step for the
conversation's timeline UI — see conversations.py.

The manager agent is a normal `create_agent` tool-calling agent. Its "tools" are
themselves full subagents (ERP costing, market analyzer, cash flow, sales target) —
each one built with `create_agent` and wrapped as a single callable tool. The
manager decides when to call each subagent, gathers their findings, and produces
the final quote + report.

This is a ROUGH STARTING POINT, not production code. All data-fetching tools
below are mocked — swap them out for real ERP/CRM/DB/API calls when ready.

Setup:
    pip install langchain langchain-openai langchain-core
    export OPENAI_API_KEY="sk-..."
    python agents.py

Swap models: set env var LLM_MODEL (defaults to "gpt-4o-mini").
"""

import os
import json
from typing import Any, Dict, Optional

from langchain_openai import ChatOpenAI
from langchain_core.tools import tool
from langchain_core.messages import ToolMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain.agents import create_agent

from dotenv import load_dotenv
load_dotenv()  # Load environment variables from .env file if present

from pydantic import BaseModel, Field

from google import genai

client = genai.Client(http_options={"api_version": "v1beta"})


# ---------------------------------------------------------------------------
# LLM
# ---------------------------------------------------------------------------

# llm = ChatOpenAI(model="gpt-5-nano")
llm = ChatOpenAI(model="gpt-5-mini")


# ---------------------------------------------------------------------------
# Mock data layer — replace each of these with real integrations
# (ERP system, market data API, internal finance DB, CRM, etc.)
# ---------------------------------------------------------------------------

@tool
def get_material_and_labor_cost(product_name: str) -> str:
    """Look up raw material, machinery, and labor cost for producing a product, from the ERP system."""
    mock_db = {
        "steel bracket": {"material_cost": 4.2, "labor_cost": 1.8, "machinery_cost": 0.9},
    }
    data = mock_db.get(
        product_name.lower(),
        {"material_cost": 5.0, "labor_cost": 2.0, "machinery_cost": 1.0, "note": "estimated - not in ERP"},
    )
    data.update({"currency": "USD", "unit": "per piece"})
    return json.dumps(data)


@tool
def get_competitor_pricing(product_name: str) -> str:
    """Search for competitor pricing on similar products."""
    return json.dumps({
        "product": product_name,
        "competitor_price_range": [9.5, 12.0],
        "currency": "USD",
        "source": "mock market data",
    })


@tool
def get_past_pricing(product_name: str, customer_name: str = "") -> str:
    """Look up past pricing quoted for this product, optionally filtered by a specific customer."""
    return json.dumps({
        "product": product_name,
        "customer": customer_name or "any",
        "last_quoted_price": 10.25,
        "quoted_on": "2025-11-02",
    })


@tool
def get_cash_flow_status() -> str:
    """Check current company cash flow position and runway."""
    return json.dumps({
        "cash_on_hand": 250000,
        "monthly_burn": 60000,
        "runway_months": 4.2,
        "risk_level": "moderate",
    })


@tool
def recommend_payment_terms(order_value: float) -> str:
    """Recommend payment terms based on order value and current cash flow position."""
    if order_value > 50000:
        terms = "50% upfront, 25% on delivery, 25% net-30"
    else:
        terms = "100% upfront or net-15"
    return json.dumps({"order_value": order_value, "recommended_terms": terms})


@tool
def get_sales_targets() -> str:
    """Fetch monthly and yearly sales/profitability targets set by CFO/Sales leadership."""
    return json.dumps({
        "monthly_target": 500000,
        "monthly_achieved": 340000,
        "yearly_target": 6000000,
        "min_margin_pct": 22,
    })


# ---------------------------------------------------------------------------
# Step 1: RFP Classifier
# ---------------------------------------------------------------------------

classifier_agent = create_agent(
    model=llm,
    tools=[],
    system_prompt=(
        "You classify whether an email is a Request for Proposal (RFP) or quote request. "
        "Respond with only the single word YES or NO."
    ),
)


def classify_rfp(email_text: str) -> tuple[bool, str]:
    """Returns (is_rfp, raw_classifier_output) so callers can record the step."""
    result = classifier_agent.invoke({"messages": [{"role": "user", "content": email_text}]})
    raw = result["messages"][-1].content
    return "YES" in raw.upper(), raw


#----------------------------------------------------------------------------
def classify_rfp_decision(email_text: str) -> tuple[bool, str]:
    """Returns a noul score along with a confidence score for the RFP classification decision."""
    result = client.decisions.create(
    model="gemini-decision-1",
    input=f"{email_text}",
    questions={
        "is_RFP": {
            "type": "noul",
            "instructions": "Is the given email a Request for Quotation (RFP) or quote request?",
            "criteria": {
                "true_description": "The product itself is broken or faulty.",
                "false_description": "Preference, sizing, shipping, or pricing complaint.",
                },
            },
        },
    )
    answer = result.answers["is_RFP"]
    print(f"P(yes)={answer.noul:.2f} confidence={answer.confidence:.2f}")
    if answer.noul > 0.7:
        return True, f"YES (confidence={answer.confidence:.2f})"
    elif answer.noul < 0.3:
        return False, f"NO (confidence={answer.confidence:.2f})"

# ---------------------------------------------------------------------------
# Step 2: Subagents, each wrapped as a single tool the manager agent can call.
# Everything is built once at module load time — no per-request factories.
# ---------------------------------------------------------------------------

erp_subagent = create_agent(
    model=llm,
    tools=[get_material_and_labor_cost],
    system_prompt="You are the ERP costing agent. Given a product, find and summarize the full "
                  "production cost breakdown (material, labor, machinery).",
)

analyzer_subagent = create_agent(
    model=llm,
    tools=[get_competitor_pricing, get_past_pricing],
    system_prompt="You are the market analyzer agent. Research competitor pricing and past pricing "
                  "for the given product/customer (including any prior project prices with this same "
                  "customer), and summarize a fair market price range.",
)

cashflow_subagent = create_agent(
    model=llm,
    tools=[get_cash_flow_status, recommend_payment_terms],
    system_prompt="You are the cash flow agent. Assess whether the company can take on this project "
                  "given current cash flow, and recommend payment terms.",
)

target_subagent = create_agent(
    model=llm,
    tools=[get_sales_targets],
    system_prompt="You are the target agent. Given sales/profitability targets, recommend how this "
                  "quote should be priced to help hit targets while respecting minimum margin.",
)


@tool
def erp_costing_agent(query: str) -> str:
    """Consult the ERP costing subagent for the full production cost breakdown
    (material, labor, machinery cost) of a product."""
    result = erp_subagent.invoke({"messages": [{"role": "user", "content": query}]})
    return result["messages"][-1].content


@tool
def market_analyzer_agent(query: str) -> str:
    """Consult the market analyzer subagent for competitor pricing, past pricing on this
    product, and past pricing for this specific customer."""
    result = analyzer_subagent.invoke({"messages": [{"role": "user", "content": query}]})
    return result["messages"][-1].content


@tool
def cash_flow_agent(query: str) -> str:
    """Consult the cash flow subagent for project viability given current cash flow,
    and a recommended payment term structure for the client."""
    result = cashflow_subagent.invoke({"messages": [{"role": "user", "content": query}]})
    return result["messages"][-1].content


@tool
def sales_target_agent(query: str) -> str:
    """Consult the sales target subagent for current monthly/yearly targets and minimum
    margin, and a pricing recommendation to help hit them."""
    result = target_subagent.invoke({"messages": [{"role": "user", "content": query}]})
    return result["messages"][-1].content


# Maps each subagent tool's name back to a friendly key for the API response.
TOOL_NAME_TO_KEY = {
    "erp_costing_agent": "erp",
    "market_analyzer_agent": "analyzer",
    "cash_flow_agent": "cashflow",
    "sales_target_agent": "target",
}


# ---------------------------------------------------------------------------
# Step 3: Quote & Report MANAGER agent — orchestrates the four subagent tools
# and synthesizes their findings into a final quote.
# ---------------------------------------------------------------------------

class FinalQuoteReport(BaseModel):
    "Final report returned by the Quote & Report manager agent after calling all four subagents."
    recommended_price: float = Field(description="The recommended final price for the RFP")
    rationale: str = Field(description="Summary of the reasoning behind the recommended price, including key insights from each subagent")
    suggested_payment_terms: str = Field(description="Recommended payment terms for the client")
    risk_flags: Optional[str] = Field(None, description="Any potential risks associated with the quote")

quote_manager_agent = create_agent(
    model=llm,
    tools=[erp_costing_agent, market_analyzer_agent, cash_flow_agent, sales_target_agent],
    system_prompt=(
        "You are the Quote & Report manager agent for an RFP pricing desk. For every request you "
        "MUST call all four tools exactly once each — erp_costing_agent, market_analyzer_agent, "
        "cash_flow_agent, and sales_target_agent — to gather cost, market, cash-flow, and target "
        "insights before answering. Once you have all four results, respond with a final report "
        "containing: 1) Recommended final price  2) Rationale  3) Suggested payment terms  "
        "4) Any risk flags."
    ),
    response_format=FinalQuoteReport
)


class ExtractedInfo(BaseModel):
    product_name: str = Field(..., description="Product being quoted")
    customer_name: str = Field(..., description="Customer/company name")


info_extractor_agent = create_agent(
    model=llm,
    tools=[],
    system_prompt=(
        "You are an information extraction agent. Given an RFP email, extract the product name "
        "(or product itself) and customer name. If either cannot be determined, give your best "
        "guess based on what's in the email."
    ),
    response_format=ExtractedInfo,
)


def extract_step_records(messages: list) -> list[Dict[str, Any]]:
    """Turn the manager agent's message history into one step record per subagent tool call,
    carrying both the query the manager sent it (input) and what it returned (output)."""
    tool_call_args: Dict[str, Any] = {}
    for message in messages:
        for tool_call in getattr(message, "tool_calls", None) or []:
            tool_call_args[tool_call["id"]] = tool_call.get("args", {})

    steps: list[Dict[str, Any]] = []
    for message in messages:
        if isinstance(message, ToolMessage):
            key = TOOL_NAME_TO_KEY.get(message.name, message.name)
            steps.append(
                {
                    "agent_name": key,
                    "step_type": "llm",
                    "input": tool_call_args.get(message.tool_call_id, {}),
                    "output": message.content,
                }
            )
    return steps


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def run_pricing_workflow(email_text: str) -> Dict[str, Any]:
    steps: list[Dict[str, Any]] = []

    is_rfp, classifier_raw = classify_rfp_decision(email_text)
    steps.append(
        {
            "agent_name": "classifier",
            "step_type": "llm",
            "input": {"email_text": email_text},
            "output": {"is_rfp": is_rfp, "raw": classifier_raw},
        }
    )
    if not is_rfp:
        return {"status": "ignored", "reason": "Not an RFP", "steps": steps}

    extracted_info: ExtractedInfo = info_extractor_agent.invoke(
        {"messages": [{"role": "user", "content": email_text}]}
    )["structured_response"]
    product_name = extracted_info.product_name
    customer_name = extracted_info.customer_name
    steps.append(
        {
            "agent_name": "extractor",
            "step_type": "llm",
            "input": {"email_text": email_text},
            "output": {"product_name": product_name, "customer_name": customer_name},
        }
    )

    request = (
        f"Product: {product_name}\n"
        f"Customer: {customer_name}\n"
        "Gather cost, market, cash-flow, and target insights using your tools, then produce the "
        "final quote and report."
    )
    result = quote_manager_agent.invoke({"messages": [{"role": "user", "content": request}]})
    messages = result["messages"]
    steps.extend(extract_step_records(messages))

    final_report_text = messages[-1].content
    structured: Optional[FinalQuoteReport] = result.get("structured_response")
    steps.append(
        {
            "agent_name": "quote_manager",
            "step_type": "llm",
            "input": {"product_name": product_name, "customer_name": customer_name},
            "output": final_report_text,
        }
    )
    steps.append(
        {
            "agent_name": "human_review",
            "step_type": "human",
            "input": None,
            "output": {"status": "pending"},
        }
    )

    return {
        "status": "quoted",
        "product_name": product_name,
        "customer_name": customer_name,
        "final_report": final_report_text,
        "recommended_price": structured.recommended_price if structured else None,
        "rationale": structured.rationale if structured else None,
        "suggested_payment_terms": structured.suggested_payment_terms if structured else None,
        "risk_flags": structured.risk_flags if structured else None,
        "steps": steps,
    }


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    sample_email = (
        "Hi team, we are Acme Manufacturing and we'd like to request a formal quote/proposal for 5000 units of steel brackets "
        "for our upcoming assembly line project. Please send pricing and terms. Thanks!"
    )
    print("=== SAMPLE EMAIL ===\n")
    print(sample_email)
    print("\n=== RUNNING PRICING WORKFLOW ===\n")

    result = run_pricing_workflow(email_text=sample_email)

    if result["status"] == "ignored":
        print("Email ignored:", result["reason"])
    else:
        print("\n=== FINAL REPORT ===\n")
        print(result["final_report"])
        print("\n=== STEPS ===\n")
        for step in result["steps"]:
            print(f"- [{step['step_type']}] {step['agent_name']}")