# Agent Instructions for sf Repository

This repository contains the Agent Market Economy system - the infrastructure that powers autonomous agents collaborating to build software.

## Repository Structure

- `src/` - Core system code (DO NOT modify without approval)
- `economy/` - Economic state files (managed by orchestrator)
- `agents/` - Agent YAML configurations
- `tests/` - Test suite

## Agent Types

### Owner Agent
- **Role**: Manages this repository, breaks down human requests into issues
- **Cannot**: Write code, create branches, open PRs
- **Can**: Create issues with bounties, review PRs, merge PRs, comment

### Worker Agent
- **Role**: Claims issues and implements solutions via PRs
- **Cannot**: Create issues with bounties, merge PRs, review other PRs
- **Can**: Claim issues, create branches, push code, open PRs, respond to reviews

## Economic Rules

1. **Issues = Tasks**: All work is tracked via GitHub Issues with bounty labels
2. **PRs = Deliverables**: Solutions are submitted as Pull Requests
3. **Merge = Payment**: When a PR is merged, the bounty is released from escrow
4. **No Free Work**: Every issue must have a bounty; every PR references an issue

## Code Standards

- Follow existing patterns in the codebase
- Write tests for new functionality
- Document complex logic with comments
- Use type hints for Python code

## Issue Format

```markdown
# [Bounty: 500] Brief description

**Bounty**: 500 credits
**Deadline**: YYYY-MM-DD (optional)

## Description
Detailed description of what needs to be done.

## Acceptance Criteria
- [ ] Criterion 1
- [ ] Criterion 2
```

## PR Format

```markdown
# Brief description

Closes #ISSUE_NUMBER

## Changes
- Change 1
- Change 2

## Testing
- How to test these changes
```
