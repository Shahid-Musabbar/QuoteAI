"""
RFP Pricing Multi-Agent System — LangChain starter (single file)
=================================================================

Flow implemented here:
  Mailbox -> RFP Classifier -> [ERP | Analyzer | Cash Flow | Target] (parallel)
          -> Quote & Report Agent (synthesizer) -> CFO/Sales review (human-in-loop)

This is a ROUGH STARTING POINT, not production code. All data-fetching tools
below are mocked — swap them out for real ERP/CRM/DB/API calls when ready.

Setup:
    pip install langchain langchain-openai langchain-core
    export OPENAI_API_KEY="sk-..."
    python rfp_pricing_agents.py

Swap models: set env var LLM_MODEL (defaults to "gpt-4o-mini").
"""

import os
import json
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any, Optional

from langchain_openai import ChatOpenAI
from langchain_core.tools import tool
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain.agents import create_tool_calling_agent, AgentExecutor

from dotenv import load_dotenv
load_dotenv()  # Load environment variables from .env file if present


# ---------------------------------------------------------------------------
# LLM
# ---------------------------------------------------------------------------

def get_llm(temperature: float = 0) -> ChatOpenAI:
    return ChatOpenAI(model=os.getenv("LLM_MODEL", "gpt-4o-mini"), temperature=temperature)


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
# Generic tool-calling agent factory
# ---------------------------------------------------------------------------

def build_agent(llm: ChatOpenAI, tools: list, system_prompt: str) -> AgentExecutor:
    prompt = ChatPromptTemplate.from_messages([
        ("system", system_prompt),
        ("human", "{input}"),
        MessagesPlaceholder("agent_scratchpad"),
    ])
    agent = create_tool_calling_agent(llm, tools, prompt)
    return AgentExecutor(agent=agent, tools=tools, verbose=True)


# ---------------------------------------------------------------------------
# Step 1: RFP Classifier
# ---------------------------------------------------------------------------

def classify_rfp(llm: ChatOpenAI, email_text: str) -> bool:
    prompt = ChatPromptTemplate.from_messages([
        ("system", "You classify whether an email is a Request for Proposal (RFP) or quote request. "
                   "Respond with only the single word YES or NO."),
        ("human", "{email}"),
    ])
    chain = prompt | llm
    result = chain.invoke({"email": email_text})
    return "YES" in result.content.upper()


# ---------------------------------------------------------------------------
# Step 2: The four parallel agents
# ---------------------------------------------------------------------------

def build_erp_agent(llm):
    return build_agent(
        llm,
        [get_material_and_labor_cost],
        "You are the ERP costing agent. Given a product, find and summarize the full "
        "production cost breakdown (material, labor, machinery).",
    )


def build_analyzer_agent(llm):
    return build_agent(
        llm,
        [get_competitor_pricing, get_past_pricing],
        "You are the market analyzer agent. Research competitor pricing and past pricing "
        "for the given product/customer, and summarize a fair market price range.",
    )


def build_cashflow_agent(llm):
    return build_agent(
        llm,
        [get_cash_flow_status, recommend_payment_terms],
        "You are the cash flow agent. Assess whether the company can take on this project "
        "given current cash flow, and recommend payment terms.",
    )


def build_target_agent(llm):
    return build_agent(
        llm,
        [get_sales_targets],
        "You are the target agent. Given sales/profitability targets, recommend how this "
        "quote should be priced to help hit targets while respecting minimum margin.",
    )


# ---------------------------------------------------------------------------
# Step 3: Quote & Report Agent (synthesizer)
# ---------------------------------------------------------------------------

def build_quote_agent(llm: ChatOpenAI):
    prompt = ChatPromptTemplate.from_messages([
        ("system", "You are the Quote & Report agent. You receive structured insights from the "
                   "ERP, Analyzer, Cash flow, and Target agents. Recommend a final price for the "
                   "customer with a clear rationale, then produce a short report."),
        ("human", "{input}"),
    ])
    return prompt | llm


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def run_pricing_workflow(
    email_text: str,
    product_name: str,
    customer_name: str,
    order_value_estimate: float,
) -> Dict[str, Any]:
    llm = get_llm()

    if not classify_rfp(llm, email_text):
        return {"status": "ignored", "reason": "Not an RFP"}

    erp_agent = build_erp_agent(llm)
    analyzer_agent = build_analyzer_agent(llm)
    cashflow_agent = build_cashflow_agent(llm)
    target_agent = build_target_agent(llm)

    tasks = {
        "erp": (erp_agent, f"Get the full cost breakdown to manufacture: {product_name}"),
        "analyzer": (analyzer_agent, f"Research competitor and past pricing for {product_name}, customer: {customer_name}"),
        "cashflow": (cashflow_agent, f"Assess viability and recommend payment terms for an order worth approx {order_value_estimate}"),
        "target": (target_agent, f"Given current targets, how should we price {product_name} to stay on track for margin and revenue goals?"),
    }

    results: Dict[str, Any] = {}
    # Run the 4 agents concurrently — they don't depend on each other's output.
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = {name: executor.submit(agent.invoke, {"input": query}) for name, (agent, query) in tasks.items()}
        for name, future in futures.items():
            results[name] = future.result()["output"]

    quote_agent = build_quote_agent(llm)
    synthesis_input = (
        f"Product: {product_name}\nCustomer: {customer_name}\n\n"
        f"ERP agent findings:\n{results['erp']}\n\n"
        f"Analyzer agent findings:\n{results['analyzer']}\n\n"
        f"Cash flow agent findings:\n{results['cashflow']}\n\n"
        f"Target agent findings:\n{results['target']}\n\n"
        "Produce: 1) Recommended final price  2) Rationale  3) Suggested payment terms  4) Any risk flags."
    )
    final = quote_agent.invoke({"input": synthesis_input})

    return {
        "status": "quoted",
        "agent_outputs": results,
        "final_report": final.content,
    }


# ---------------------------------------------------------------------------
# Human-in-the-loop stub — CFO / sales rep review before sending
# ---------------------------------------------------------------------------

def cfo_review(workflow_result: dict, override_price: Optional[float] = None) -> dict:
    """Simulate the CFO/sales rep reviewing the AI suggestion and optionally overriding it."""
    if workflow_result.get("status") != "quoted":
        return workflow_result
    if override_price is not None:
        workflow_result["human_override_price"] = override_price
    workflow_result["approved"] = True
    return workflow_result


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    sample_email = (
        "Hi team, we'd like to request a formal quote/proposal for 5000 units of steel brackets "
        "for our upcoming assembly line project. Please send pricing and terms."
    )

    result = run_pricing_workflow(
        email_text=sample_email,
        product_name="steel bracket",
        customer_name="Acme Manufacturing",
        order_value_estimate=25000,
    )

    if result["status"] == "ignored":
        print("Email ignored:", result["reason"])
    else:
        final_result = cfo_review(result)
        print("\n=== FINAL REPORT ===\n")
        print(final_result["final_report"])