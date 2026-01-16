"""Simulation runner for the agent market economy."""

import argparse
import random
from uuid import uuid4

from src.core.types import Agent, Problem
from src.core.ledger import Ledger
from src.core.escrow import EscrowManager
from src.bank.bank import Bank
from src.bank.credit_score import CreditScorer
from src.market.controller import MarketController
from src.agents.base import SimpleAgent
from src.agents.decision import DecisionEngine
from src.agents.spawner import AgentSpawner


def create_market() -> tuple[Ledger, Bank, MarketController, AgentSpawner]:
    """Create a fresh market with all components."""
    ledger = Ledger()
    scorer = CreditScorer()
    bank = Bank(ledger, scorer)
    escrow = EscrowManager()
    market = MarketController(ledger, bank, escrow)
    spawner = AgentSpawner(ledger, market)

    return ledger, bank, market, spawner


def create_agent(
    market: MarketController,
    bank: Bank,
    name: str,
    initial_loan: int = 1000,
    tier: int = 1,
    capabilities: dict[str, float] | None = None,
) -> SimpleAgent:
    """Create and register an agent with initial funding."""
    agent = Agent(
        id=uuid4(),
        name=name,
        tier=tier,
        reputation=1.0,
    )

    market.register_agent(agent, initial_balance=0)

    if initial_loan > 0:
        loan = bank.request_loan(agent.id, initial_loan)
        if loan:
            print(f"  {name} received loan of {initial_loan} credits at {loan.interest_rate:.1%} interest")

    decision_engine = DecisionEngine()
    if capabilities:
        decision_engine.register_capabilities(agent.id, capabilities)

    def solver(problem: Problem) -> str:
        return f"Solution by {name}: Solved '{problem.description}'"

    def evaluator(problem: Problem) -> float:
        if capabilities:
            for cap in capabilities:
                if cap in problem.description.lower():
                    return 0.7 + random.random() * 0.3
        return 0.3 + random.random() * 0.4

    return SimpleAgent(
        agent=agent,
        market=market,
        solver=solver,
        evaluator=evaluator,
        decision_engine=decision_engine,
    )


def run_simple_exchange(market: MarketController, bank: Bank) -> None:
    """Run a simple two-agent exchange scenario."""
    print("\n=== Simple Exchange Scenario ===\n")

    alice = create_agent(
        market, bank, "Alice",
        initial_loan=500,
        capabilities={"python": 0.9, "api": 0.7},
    )
    bob = create_agent(
        market, bank, "Bob",
        initial_loan=500,
        capabilities={"frontend": 0.8, "javascript": 0.9},
    )

    print(f"\nAlice balance: {alice.balance}")
    print(f"Bob balance: {bob.balance}")

    print("\nAlice posts a frontend problem...")
    problem = market.post_problem(
        creator_id=alice.id,
        description="Build a frontend dashboard with JavaScript",
        bounty=100,
        acceptance_criteria="Working dashboard with charts",
    )

    if problem:
        print(f"  Problem posted: {problem.description}")
        print(f"  Bounty: {problem.bounty} credits")
        print(f"  Alice balance after escrow: {alice.balance}")

        print("\nBob claims the problem...")
        claimed = market.claim_problem(problem.id, bob.id)
        if claimed:
            print("  Problem claimed successfully")

            print("\nBob submits solution...")
            solution = market.submit_solution(
                problem.id,
                bob.id,
                "Dashboard implementation with React charts",
            )

            if solution:
                print(f"  Solution submitted: {solution.artifact}")

                print("\nAlice accepts the solution...")
                accepted = market.accept_solution(solution.id)
                if accepted:
                    print("  Solution accepted!")
                    print(f"\nFinal balances:")
                    print(f"  Alice: {alice.balance} credits")
                    print(f"  Bob: {bob.balance} credits")


def run_hierarchical_scenario(
    market: MarketController,
    bank: Bank,
    spawner: AgentSpawner,
) -> None:
    """Run a hierarchical delegation scenario."""
    print("\n=== Hierarchical Delegation Scenario ===\n")

    manager = create_agent(
        market, bank, "Manager",
        initial_loan=1000,
        capabilities={"coordination": 0.9},
    )

    print(f"Manager balance: {manager.balance}")

    print("\nManager spawns a worker sub-agent...")
    worker = spawner.spawn(
        parent=manager,
        name="Worker-1",
        allocation=200,
        solver=lambda p: f"Worker solution for: {p.description}",
        evaluator=lambda p: 0.8,
    )

    if worker:
        print(f"  Worker spawned with {worker.balance} credits")
        print(f"  Manager balance after allocation: {manager.balance}")

        print("\nExternal agent posts a problem...")
        client = create_agent(
            market, bank, "Client",
            initial_loan=500,
        )

        problem = market.post_problem(
            creator_id=client.id,
            description="Implement data processing pipeline",
            bounty=150,
        )

        if problem:
            print(f"  Problem: {problem.description}")
            print(f"  Bounty: {problem.bounty}")

            print("\nManager posts sub-problem for worker...")
            sub_problem = market.post_problem(
                creator_id=manager.id,
                description="Implement data processing pipeline",
                bounty=100,
            )

            if sub_problem:
                print(f"  Sub-problem bounty: {sub_problem.bounty}")

                print("\nWorker claims and solves sub-problem...")
                if market.claim_problem(sub_problem.id, worker.id):
                    solution = market.submit_solution(
                        sub_problem.id,
                        worker.id,
                        "Pipeline implementation",
                    )
                    if solution:
                        market.accept_solution(solution.id)
                        print(f"  Worker earned: {worker.balance} credits")

                print("\nManager claims main problem and delivers...")
                if market.claim_problem(problem.id, manager.id):
                    main_solution = market.submit_solution(
                        problem.id,
                        manager.id,
                        "Pipeline implementation (delegated)",
                    )
                    if main_solution:
                        market.accept_solution(main_solution.id)

                print(f"\nFinal balances:")
                print(f"  Client: {client.balance}")
                print(f"  Manager: {manager.balance}")
                print(f"  Worker: {worker.balance}")
                print(f"  Manager profit margin: {manager.balance - 800} credits")


def run_multi_agent_market(
    ledger: Ledger,
    bank: Bank,
    market: MarketController,
    num_agents: int = 5,
    num_rounds: int = 10,
) -> None:
    """Run a multi-agent market simulation."""
    print(f"\n=== Multi-Agent Market Simulation ===")
    print(f"    Agents: {num_agents}, Rounds: {num_rounds}\n")

    capability_pool = ["python", "javascript", "api", "database", "frontend", "backend", "ml", "data"]

    agents: list[SimpleAgent] = []
    for i in range(num_agents):
        caps = random.sample(capability_pool, k=random.randint(2, 4))
        capabilities = {cap: 0.5 + random.random() * 0.5 for cap in caps}

        agent = create_agent(
            market, bank, f"Agent-{i+1}",
            initial_loan=500,
            capabilities=capabilities,
        )
        agents.append(agent)

    print("Starting market simulation...\n")

    for round_num in range(num_rounds):
        poster = random.choice(agents)
        req = random.choice(capability_pool)
        bounty = random.randint(50, 200)

        if poster.balance >= bounty:
            problem = market.post_problem(
                creator_id=poster.id,
                description=f"Need help with {req} task",
                bounty=bounty,
            )

            if problem:
                for agent in agents:
                    if agent.id == poster.id:
                        continue
                    if agent.balance < 10:
                        continue

                    score = agent.evaluate_problem(problem)
                    if score > 0.5 and random.random() < score:
                        if market.claim_problem(problem.id, agent.id):
                            solution = market.submit_solution(
                                problem.id,
                                agent.id,
                                f"Solution for {req}",
                            )
                            if solution and random.random() < 0.8:
                                market.accept_solution(solution.id)
                            break

    print("\nFinal state:")
    print("-" * 40)

    total_balance = 0
    for agent in agents:
        balance = agent.balance
        total_balance += balance
        loans = bank.get_active_loans(agent.id)
        debt = sum(l.outstanding for l in loans)
        net = balance - debt
        print(f"  {agent.agent.name}: {balance:4d} credits, {debt:4d} debt, net: {net:+4d}")

    print("-" * 40)
    print(f"  Total credits in circulation: {total_balance}")
    print(f"  Total outstanding loans: {bank.get_total_outstanding()}")
    print(f"  Ledger entries: {len(ledger)}")


def main():
    parser = argparse.ArgumentParser(description="Agent Market Economy Simulation")
    parser.add_argument(
        "--scenario",
        choices=["simple", "hierarchical", "market", "all"],
        default="all",
        help="Scenario to run",
    )
    parser.add_argument(
        "--agents",
        type=int,
        default=5,
        help="Number of agents for market simulation",
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=10,
        help="Number of rounds for market simulation",
    )

    args = parser.parse_args()

    if args.scenario in ("simple", "all"):
        ledger, bank, market, spawner = create_market()
        run_simple_exchange(market, bank)

    if args.scenario in ("hierarchical", "all"):
        ledger, bank, market, spawner = create_market()
        run_hierarchical_scenario(market, bank, spawner)

    if args.scenario in ("market", "all"):
        ledger, bank, market, spawner = create_market()
        run_multi_agent_market(ledger, bank, market, args.agents, args.rounds)


if __name__ == "__main__":
    main()
