# Scaling test results

Live tests of the Azure backend with three simulated players per game: bursts of 1 to 20 games
on 29 December 2026, and paced runs of 100 and 250 games on 30 December 2026.

## Summary

- **250 games (750 simulated players) ran at the same time and all finished.** None of the
  10,942 requests failed or needed a retry. All 250 games were active together for 94 seconds.
- **Response times stayed flat.** At full load the 95th percentile was 357 ms with 100 games
  and 376 ms with 250. On the server it was 299 ms and 279 ms.
- **Database use grew in line with games:** about 655 request units (RU) per game at both sizes.
- **Instances grew far less than load:** 14 at 100 games and 16 at 250.
- **This shows concurrency, not maximum throughput.** The limit of the backend was not found.

## Comparison

| | 1 | 5 | 10 | 20 | 100 | 250 |
|---|---:|---:|---:|---:|---:|---:|
| Test | Burst | Burst | Burst | Burst | Paced | Paced |
| Simulated players | 3 | 15 | 30 | 60 | 300 | 750 |
| Games active together (measured) | 1 | up to 5 | up to 10 | up to 20 | 100 | 250 |
| Games that finished all rounds | 1 | 5 | 10 | 20 | 100 | 250 |
| Requests, whole run | 29 | 145 | 290 | 580 | 4,354 | 10,942 |
| Failed requests | 0 | 0 | 0 | 0 | 0 | 0 |
| Requests per second | 2.3 | 13.7 | 24.0 | 41.9 | 25.5 | 55.3 |
| Backend instances used | 13 | 13 | 15 | 15 | 14 | 16 |
| Submit pattern, server p95 | 550 ms | 350 ms | 345 ms | 341 ms | 342 ms | 337 ms |
| Get assignment, server p95 | 63 ms | 61 ms | 62 ms | 62 ms | 62 ms | 63 ms |
| Estimated cost of the run | | | | $0.06 | $0.40 | $1.01 |

**Compare the two tests with care.** Burst players never paused, so 20 burst games were nearly as
busy as 250 paced ones. Paced players acted over minutes, like real players. For 100 and 250 games,
the requests per second and p95 rows cover the 80 seconds of full load; other rows cover the whole
run. The paced mix also has more light "get room" requests, so only the two single-operation rows
compare directly. "Up to" means those games started together but overlap was not measured.

![Throughput, response time and instances from 1 to 250 games](scaling-comparison.svg)

## Paced runs in detail

| | 100 games | 250 games |
|---|---:|---:|
| Whole run: average / p95 response, client | 222 / 845 ms | 230 / 828 ms |
| Full load: average / p95 response, client | 120 / 357 ms | 142 / 376 ms |
| Full load: average / p95 response, server | 80 / 299 ms | 70 / 279 ms |
| Busiest second | 46 requests | 75 requests |
| Database use, whole run | 65,436 RU | 163,725 RU |
| Full load: busiest second, database (limit 5,000 RU/s) | 445 RU | 702 RU |
| Throttling: database / AI | 0 / 0 | 0 / 0 |
| AI prompt checks | 300 | 750 |
| Endgame AI requests | 0 | 0 |

The whole-run p95 is higher because it includes prompt submission, which waits for an AI check.
Azure logged exactly as many requests as the test sent.

![Active games, requests per second and instances during the 250-game run](scaling-250-timeline.svg)

### Horizontal scaling

In the quiet minutes before testing, Azure reported 2 or 3 instances. In the 250-game run, 6 to 12
instances answered requests in each 20 seconds of the first 3 minutes. That reached 16 with about
80 games active, and stayed at 16 up to 250. Four of them were new. Azure therefore did scale out
automatically, but not in proportion to games. At full load each instance handled only about
3.5 requests a second, so there was little reason to add more.

At any moment in the 250-game full load, only about 4 requests were being processed across all 16
instances (Little's law: 54 requests/s x 0.07 s). More instances would have sat idle.

### Cost

Estimated from logged use at list prices, before free allowances. Azure bills arrive later.

| | Functions | AI | Database | Total |
|---|---:|---:|---:|---:|
| 100 games | $0.33 | $0.06 | $0.02 | $0.40 |
| 250 games | $0.82 | $0.14 | $0.05 | $1.01 |
| Two invalid attempts | | | | about $0.26 |
| **All paced testing** | | | | **about $1.67** |

## Estimated maximum capacity

These are estimates, not test results. Method: bottleneck analysis with Little's law
(games active = games started per minute x game length), using measured use per game and each
service's limit. Assumptions: 3 players, 10-minute games, load spread evenly, and database and
Functions kept at or below 70% of their limits to leave room for peaks.

| Limit, lowest first | Measured use per full game | Limit | Estimated games at once |
|---|---:|---:|---:|
| SignalR Free connections | 3 | 20 | **6** |
| AI, all features on time | 22,600 tokens, 21 requests | 100,000 tokens/min | **about 45** |
| AI, prompt checks only | 3 requests | 100 requests/min | **about 330** |
| Cosmos DB | about 4,200 RU | 5,000 RU/s | **about 500** |
| Azure Functions | about 450 requests | 100 instances | **about 600 to 1,100** |

- **Today, with real browsers: about 6 games**, because of SignalR.
- **Without the SignalR limit: about 45 games** with every AI feature on time. Beyond that, endgame AI
  would run late or be skipped, but games could continue until prompt checks run out at about 330.
- **With more AI capacity too: about 500 games (1,500 players)**, where the database becomes the limit.

Use per game comes from one live game on 29 December with every AI feature on, plus about 100 room
checks for a 10-minute game. The Functions range assumes 6.5 requests a second per instance (the busiest
average seen) to 12 (the most one instance handled in a second). Shorter games lower the AI and
database figures in proportion. The 250-game test, which had no endgame AI, fits these estimates.
Only a test to failure would confirm them.

## Text for the report

### Section 3: measured performance

> We load-tested the deployed backend with up to 250 simultaneous games (750 simulated players).
> All 250 games completed and none of the 10,942 requests failed. At full load the backend served
> 55 requests per second with a 95th percentile response time of 376 ms, against 357 ms at 100
> games. Submitting a pattern took 337 ms at the server's 95th percentile, against 341 ms in an
> earlier 20-game test. Azure Functions used up to 16 instances, and database use stayed at about
> 655 request units per game. The run cost an estimated $1.01. SignalR connections, voting and
> endgame AI were excluded.

### Section 5: critical evaluation

> The serverless design met its scalability aim for backend requests: 2.5 times as many games
> caused almost no change in response time, without changing any Azure settings. Scaling was not
> proportional, however. Azure ran 14 instances for 100 games and 16 for 250, because game requests
> are short and the instances had spare capacity. Our results therefore show elastic capacity and
> stable performance under realistic pacing, but not the backend's maximum throughput. From measured
> use per game, we estimate that the database would become the limit at about 500 simultaneous games.
>
> The tests also show that other services would limit us first. Free SignalR allows about 20
> connections, or six three-player games, so 250 real games could not receive live updates. With all
> endgame AI enabled, we estimate that our token limit supports about 45 simultaneous games. Our AI
> deployment allows 100 requests a minute and every prompt is checked, so only about 33 games can
> start each minute. We spread game starts over nine minutes to respect this. After idle periods,
> cold starts add about five seconds to early requests. Growing further would need a paid SignalR
> tier, a higher AI quota or queued prompt checks, and possibly always-ready instances, each of
> which trades cost for capacity.

## Method for the paced runs

1. Games started one after another at 85 prompt checks a minute, under the AI limit of 100.
   Prompts were written by the test, not generated by AI.
2. Every game kept playing its three rounds until all games were active, then for 80 more seconds.
   During that time each player also re-checked the room every 15 to 20 seconds, as the real
   browser app does.
3. Each game was ended straight after its last round, before any endgame AI. Its room was then
   returned to the lobby, where the app deletes it after 30 idle minutes.
4. The plan was to stop if over 10% of recent requests failed, and to run 250 games only if 100
   were stable. No Azure setting or application code was changed.

## Limits

- Each size had one valid run, from one laptop on one connection.
- Not covered: SignalR connections, voting, results, endgame AI, and load lasting many minutes.
- The burst test opened a new connection for each request; the paced test reused them. Client
  times are therefore not directly comparable between the two, but server times are.

### Invalid attempts

Two earlier 100-game attempts were discarded, and their data is kept. In the first, the laptop could
not open connections to Azure from 76 active games; the cause was not found, and Azure returned no
errors for the requests it received. In the second, the laptop went to sleep. Neither reached full
load. Games they left unfinished triggered 33 small endgame AI requests, about $0.02.

## Raw evidence

`scaling-evidence/` holds every request (`requests_*.csv`), every game (`games_*.json`), the Azure
query results (`azure_logs.json`), network checks (`control_*.json`), the burst results, the invalid
attempts and the scripts. It contains no room codes or player tokens. In `azure_logs.json`, the
100-game AI count of 692 includes the start of the next run; that run itself made 300.

## Burst test: 1 to 20 games

Run against the live Azure backend on 29 December 2026, 16:08 to 16:14 UTC, with 3 simulated
players per game. No real players were using the app.

### Summary

- **All 36 games completed with no failed requests**, up to 20 games (60 players) at once.
- **Throughput rose 18 times for 20 times the games**, from 2.3 to 41.9 requests per second,
  while average response time stayed between 327 and 435 ms.
- **Azure added backend instances automatically.** The first game after a quiet period used 13,
  of which 12 were new. Two more were added during the 10-game run.
- **Instances did not grow in step with load.** Once 13 to 15 were awake, they handled 20 games
  without Azure adding more. The backend's limit was not reached.

![Throughput, response time and instances at 1, 5, 10 and 20 games](scaling-results.svg)

### Multi-room performance

Measured by the load-test client, so times include the network.

| Games | Players | Completed | Requests | Failed | Duration | Requests/s | Average | 95th percentile |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 3 | 1/1 | 29 | 0 | 12.5 s | 2.3 | 430 ms | 1,619 ms |
| 5 | 15 | 5/5 | 145 | 0 | 10.6 s | 13.7 | 358 ms | 1,301 ms |
| 10 | 30 | 10/10 | 290 | 0 | 12.1 s | 24.0 | 327 ms | 1,008 ms |
| 20 | 60 | 20/20 | 580 | 0 | 13.8 s | 41.9 | 435 ms | 1,536 ms |

95th percentile response time by step, in ms:

| Step | 1 game | 5 games | 10 games | 20 games |
|---|---:|---:|---:|---:|
| Create room | 206 | 186 | 160 | 174 |
| Join | 176 | 324 | 230 | 288 |
| Ready | 251 | 246 | 260 | 243 |
| Start | 264 | 224 | 237 | 226 |
| Submit prompt (includes an AI moderation call) | 2,031 | 1,808 | 1,166 | 2,544 |
| Get assignment | 161 | 164 | 164 | 755 |
| Submit pattern | 606 | 451 | 439 | 853 |
| Get room | 178 | 142 | 164 | 380 |

Submitting a prompt is the slowest step because it waits for an AI moderation check.
At 20 games, "Get assignment" took longer for the client, but its server time stayed at about
62 ms. The extra delay was therefore outside the function code, for example in the network,
request queueing or the single test computer.

### Azure instance count

From Application Insights: the separate backend instances that answered requests in each run.

| Run | Instances used | New in this run | Busiest second (requests) | Server average | Server 95th percentile |
|---|---:|---:|---:|---:|---:|
| Cold start, 1 game | 13 | 12 | 4 | 1,547 ms | 4,104 ms |
| 1 game | 13 | 0 | 5 | 350 ms | 1,555 ms |
| 5 games | 13 | 0 | 23 | 272 ms | 1,495 ms |
| 10 games | 15 | 2 | 41 | 237 ms | 912 ms |
| 20 games | 15 | 0 | 97 | 241 ms | 862 ms |

Azure logged no server errors, no Cosmos DB throttling (429) and no AI rate limiting. A few
requests at the edges of a run fall outside its time window, so the server figures cover
93 to 99% of each run's requests.

#### Cold start

The first game began while the app was idle and took 73 seconds, against 12.5 seconds for the
same game once warm. Its early requests kept landing on new instances, each needing about
5 seconds to start. Keeping one or more instances always ready would reduce this, at extra cost.

### Method

1. One cold game, then 1, 5, 10 and 20 games starting together, with a 45-second gap between runs.
2. Each game: create, join, ready, start, submit prompts, three composing rounds, then reach the
   listening stage. The host then ended the game, outside the measurements.
3. The test used `backend/load_test.py` through a small wrapper, because the script was still
   sending patterns to an old address. The script has since been fixed.

### Limits of this test

- Each level was run once, for 11 to 14 seconds. These are short bursts, not sustained load.
- The levels ran in order on an app that was already warm, so the instance counts are not
  independent of each other.
- Simulated players act without pausing, so each game is much busier than a real one.
- It did not cover SignalR connections, voting, results or the AI analysis after a game. The Free
  SignalR tier allows about 20 connections, so **20 real games of 3 players would exceed it**.
  That is the first scaling limit to remove, by moving to a paid SignalR tier.
