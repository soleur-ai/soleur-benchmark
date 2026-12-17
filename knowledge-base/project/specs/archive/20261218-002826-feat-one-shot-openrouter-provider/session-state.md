# Session State

## Plan Phase
- Plan file: knowledge-base/project/plans/2026-12-17-feat-openrouter-cloud-provider-plan.md
- Status: complete
- Plan artifact: complete (selector=branch)
- run_health_dir: .soleur/runs/feat-one-shot-openrouter-provider-20261217T205029Z

### Errors
- Context7 monthly quota hit; OpenRouter facts verified against openrouter.ai/docs and the public GET /api/v1/models list instead.
- Planning used its two CTO ruling rounds; one technical row (proxy path allowlist, strip_body, error-body rebuild) left pending with the stricter default applied.
- Plan review found P3 ("key never reaches a harness") false on main: run_cli passes **os.environ. Fixed in plan via runner.child_env() + AC9g.
- Guard-contract lint initially failed (missing "Mutation matrix" label); fixed.

### Decisions
- OpenRouter is a second entry in config/cloud-catalog.yaml providers list behind OPENROUTER_API_KEY; no adapter layer.
- Costs prefer OpenRouter's usage.cost, fall back to tokens x $ price; public model list browsable without a key, snapshot price stored at add time.
- One extra_body provider {data_collection: deny} on direct and harness paths (CTO ruling A); require_parameters dropped.
- Failed final proxied model call fails the harness run; 401/402 bodies replaced by fixed messages; other error bodies reduced to code+message.
- Provider keys stripped from harness env; secrets scrubbed before store/share; proxy relays only the paths harnesses use.

### Components Invoked
- soleur:plan, soleur:plan-review, soleur:deepen-plan
- Agents: engineering:cto (x2), architecture-strategist, code-simplicity-reviewer, security-sentinel, test-design-reviewer, framework-docs-researcher, product:cpo, spec-flow-analyzer, ux-design-lead, legal:clo, general-purpose (x2)
- Scope note: planning also wrote wireframes under knowledge-base/product/design/new-campaign/ (design artifact, no product code).
run_health_dir: .soleur/runs/feat-one-shot-openrouter-provider-20261217T205029Z
cto_spawns=1
