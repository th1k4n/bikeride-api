## AI Usage Reflection
1. Which AI tool or tools did you use?
    - Claude Sonnet 4.5 and OpenCode with integrations of OpenAI 5.3 Codex
2. What prompts or instructions did you give?
    - Asking LLM to suggest implementation plan and database schematics
        ```
        [The document provided by user]
        Additional Technical requirement:
        Use uv with python uvicorn for async operations
        use postgresDB as the database
        seperate db services from the core python app API service, connect both via docker network
        
        Write up a plan and database schemtics for the service.
        Consider the related bike related component like bike-locks and allow future expension
        ``` 
    - Implement the plan with Human-in-the-loop, allowing developer to do checking and verify the code works.
        ```
        Implement the @plan.md by steps. Stop after each phase for the checking
        ```   
    - Building testcase `tests/` with pytest to test out the implementation was correct
    - Creating the `README.md` with further instructions for creating the schematics with `mermaid` graphs.

3. What mistakes, weaknesses, or blind spots did the AI-generated output have?
    - With longer prompts and user requirements, the context windows blews up and the LLM unable to retrieve the correct requirements even with providing markdown file for planned development stages. Including skipping the environment variables, and hallucinating the pricing rules.
    - LLM tend to create a really large scale project, with ready for many useable but not necessary planning for this simple API project. Those are useful in expension for later on, but it could be too complex for the 2-3hr size prototype. 

4. What did you manually verify, fix, or improve?
    - Fixing the scope of the project as the original plan was way larger.
    - Suggstion of the scope with `uv` and `PostgresDB` for better performance and better asynchronous handling.
    - Verifying the updated `.env` would be orchestrated into the app
    - Starting the database instance with integation of existing selfhosted server, and connect the local uvicorn app with the remote database.
    - The test database implementation fix was done by hand, as the long latency (processing time) of LLM, these minor fix are quicker to done by hand with assist of smaller LLM models.
    - Verify the testcases and the results as some generated values are incorrect.
    - All the `git commits` are done manually to avoid the creditential leak and allow space for checking.

## Optional System Design Question
The current implementation had planned for these expension of the user-base and the assets. The backend would include `Kafka` as a broker-service to assist the current client-database structure, detailed below:

### System Architecture
```mermaid
flowchart LR
    C[Mobile/Web Client] --> API[API Service<br>FastAPI + Uvicorn]
    API --> ORCH[Ride Orchestrator]
    ORCH --> DB[(PostgreSQL<br>Source of truth)]
    ORCH --> OUTBOX[Outbox Table<br>in PostgreSQL]
    OUTBOX --> RELAY[Outbox Relay Publisher]
    RELAY --> KAFKA[(Kafka Broker)]
    KAFKA --> LGW[Lock Gateway<br>Device protocol adapter]
    LGW --> LOCKS[Smart Locks / IoT Network]
    LOCKS --> LGW
    LGW --> KAFKA
    KAFKA --> PRICING[Pricing Service]
    PRICING --> DB
    PRICING --> KAFKA
    KAFKA --> WALLET[Wallet Service]
    WALLET --> DB
    WALLET --> KAFKA
    KAFKA --> PROJ[Read Projection / Notification Worker]
    PROJ --> DB
```
- API Service: authentication + request handling (start_ride, end_ride, status).
- Ride Orchestrator: enforces rules (one active ride per user/bike, status transitions).
- PostgreSQL: transactional truth for rides, lock commands, events, pricing totals, balances.
- Outbox + Relay: prevents dual-write inconsistency between DB and Kafka.
- Kafka: decouples lock operations, pricing, wallet, and downstream consumers.
- Lock Gateway: translates internal command events to smart-lock protocol and publishes ACK/timeouts.
- Pricing + Wallet: asynchronous post-ride processing with idempotent event handling.

### Start Ride Flow
```mermaid
sequenceDiagram
    autonumber
    participant U as User App
    participant API as API Service
    participant O as Ride Orchestrator
    participant DB as PostgreSQL
    participant OB as Outbox Relay
    participant K as Kafka
    participant LG as Lock Gateway
    participant SL as Smart Lock
    U->>API: POST /rides/start (user_id, bike_id)
    API->>O: Validate request
    O->>DB: Tx: create ride(status=starting) + lock_command(queued) + outbox event
    DB-->>O: Commit OK
    O-->>API: 202 Accepted (pending_lock_confirmation)
    OB->>DB: Poll unsent outbox rows
    OB->>K: Publish lock.unlock.request (key=bike_id)
    K->>LG: Consume unlock request
    LG->>SL: Send unlock command
    SL-->>LG: ACK unlock success
    LG->>K: Publish lock.unlock.ack (ride_id,bike_id,success)
    K->>O: Consume unlock ACK
    O->>DB: Tx: ride -> active, set started_at, append ride_event, outbox ride_started
    DB-->>O: Commit OK
```
- Client gets immediate deterministic response while lock confirmation completes asynchronously.
- State transition to active only after ACK is persisted.
- If no ACK, ride remains transitional (starting) until timeout policy resolves.

### End Ride + Pricing + Wallet Flow
```mermaid
sequenceDiagram
    autonumber
    participant U as User App
    participant API as API Service
    participant O as Ride Orchestrator
    participant DB as PostgreSQL
    participant OB as Outbox Relay
    participant K as Kafka
    participant LG as Lock Gateway
    participant SL as Smart Lock
    participant P as Pricing Service
    participant W as Wallet Service
    U->>API: POST /rides/{id}/end
    API->>O: End ride request
    O->>DB: Tx: lock_command(lock) + ride(status=ending) + outbox lock.request
    DB-->>O: Commit OK
    O-->>API: 202 Accepted (pending_lock_confirmation)
    OB->>K: Publish lock.lock.request (key=bike_id)
    K->>LG: Consume lock request
    LG->>SL: Send lock command
    SL-->>LG: ACK lock success
    LG->>K: Publish lock.lock.ack
    K->>O: Consume lock ACK
    O->>DB: Tx: ride->completed, set ended_at, outbox ride.completed
    DB-->>O: Commit OK
    OB->>K: Publish ride.completed
    K->>P: Consume ride.completed
    P->>DB: Compute fare, persist subtotal/total
    P->>K: Publish fare.computed (ride_id,user_id,total)
    K->>W: Consume fare.computed
    W->>DB: Atomic debit/refund on users.stored_money_cents
    W->>K: Publish wallet.updated / debt.recorded
```
- End-ride completion is lock-ACK driven; pricing and wallet are event-driven after completion.
- Wallet updates remain DB-atomic to protect monetary correctness.
- If insufficient funds, persist debt/policy outcome without losing ride completion record.

### Ride Lifecycle State Machine & Failure Handling
```mermaid
stateDiagram-v2
    [*] --> starting: start_ride accepted
    starting --> active: unlock ACK success
    starting --> failed: unlock timeout / repeated failure
    starting --> cancelled: user/system cancel before unlock
    active --> ending: end_ride requested
    ending --> completed: lock ACK success
    ending --> failed: lock timeout / lock error
    completed --> [*]
    failed --> [*]
    cancelled --> [*]
```
- starting and ending are explicit transitional states for device-confirmation windows.
- active is reached only on successful unlock ACK.
- completed is reached only on successful lock ACK; pricing and wallet then run asynchronously from ride.completed events.
- deterministic failure outcomes are stored for retries/support/audit.
    - Lock command timeout / no ACK
        - Keep ride in starting/ending with client status pending_lock_confirmation.
        - Retry with exponential backoff using same idempotency_key (safe re-send).
        - On timeout threshold, mark operation failed deterministically, emit failure event, and allow user-safe retry/recover flow.
    - Balance debit race / insufficient funds at ride end
        - Persist ride completion + fare result in PostgreSQL.
        - Apply atomic wallet update with row lock to prevent concurrent double-debit issues.
        - If funds are insufficient, write debt_recorded state and enforce policy (top-up required / ride restriction) without rolling back completed ride.