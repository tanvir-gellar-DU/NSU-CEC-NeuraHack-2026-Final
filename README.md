# NRW Command – Water Loss & Leak Prioritization Command Platform

NeuraHack 2026 Final (NSU CEC). Decision support for a water-utility control room: four intelligence roles
(temporal NRW anomaly, hydraulic stress, citizen-report NLP, impact & crews) fused by an explicit policy into a
ranked investigation queue with honest confidence, human-owned cases and a full audit trail. Nothing is
auto-dispatched.

| Folder | Contents |
|---|---|
| [`water-command/`](water-command/) | The application: code, tests, Docker, docs, load test. **Start with [water-command/README.md](water-command/README.md)** |
| [`Data_Pack/`](Data_Pack/) | The provided starter data: samples, schemas, scenarios A–E |

## Quick start
```bash
git clone https://github.com/tanvir-gellar-DU/NSU-CEC-NeuraHack-2026-Final.git
cd NSU-CEC-NeuraHack-2026-Final/water-command
docker compose up --build                          # → http://localhost:8000
docker compose --profile monitoring up --build     # + Prometheus :9090, Grafana :3000
```

**Deliverables:**
- Architecture diagram: [`water-command/deliverables/architecture/`](water-command/deliverables/architecture/)
- Synthetic data: [`water-command/deliverables/synthetic_data/`](water-command/deliverables/synthetic_data/)
- Guide (problem, solution, user manual): [`water-command/docs/SOLUTION_GUIDE.md`](water-command/docs/SOLUTION_GUIDE.md)

## Live demo
https://nrw-command-share.onrender.com

> **Note:** this is hosted on a free plan. The first visit can take up to a minute while the server wakes up,
> and data resets on restart. For the full experience, including the monitoring stack, run it locally with
> `docker compose up`.
