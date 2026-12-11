# AERIS

AERIS is a university project exploring airport disruption recovery. It uses a simulated Heathrow scenario with 300 flight movements and 150 aircraft rotations.

The application shows shared resource connections, simulates delays, compares recovery plans and checks approval requirements before recommending changes.

## Built with

React, TypeScript, FastAPI, SQLite, NetworkX, OR-Tools and Docker.

## Run locally

```bash
docker build -t aeris .
docker run --rm -p 10000:10000 aeris
```

Open http://localhost:10000.

## Links

- [Live application](https://aeris-aviation-intelligence.onrender.com/)
- [GitHub repository](https://github.com/maanakchopra15/AERIS-Aviation-Intelligence-Resilience-System)

AERIS is a research prototype. The schedules and resources are simulated, and the application is not intended for live airport operations.
