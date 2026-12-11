# AERIS
### Aviation Intelligence and Resilience System

AERIS is a final-year Computing Science project developed to explore intelligent airport disruption recovery and operational decision-making.

The system uses a simulated Heathrow dataset containing 300 flight movements and 150 aircraft rotations. It analyses resource dependencies, identifies how delays affect connected operations and generates recovery plans while considering scheduling constraints.

### Key Features

- **FlightChain:** Visualises connections between aircraft rotations and shared resources using graph algorithms.
- **Ripple Detection:** Simulates how disruptions propagate through airport operations.
- **Recovery Optimisation:** Uses OR-Tools to identify feasible scheduling alternatives and reduce cumulative delays.
- **Decision Intelligence:** Evaluates resource reassignment approvals and provides validated fallback options.

### Technologies

React, TypeScript, Python, FastAPI, SQLite, NetworkX, OR-Tools and Docker.

### Project Links

**Live Application:** https://aeris-aviation-intelligence.onrender.com/

AERIS is a research prototype using simulated operational data and is not intended for live airport operations.