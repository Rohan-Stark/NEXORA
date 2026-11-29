## Bottlenecks

- **Every task succeeded** at 10, 25 and 50 concurrent tasks (100 % success, no failures), with two agents.
- **Start latency grows with concurrency**: the median time from placement to the process running was 0.6 s at 10 tasks,
  2.3 s at 25 and 10.0 s at 50. The run itself stays short (the programs sleep for 4 s, 2.6–5.6 s measured), so the
  extra delay is in getting work *started*, not running it. With 50 tasks two agents had to launch 25 each, and one
  agent receives new work only on a heartbeat and launches it in its own loop; on a host with very little memory free,
  starting 25 Python processes is itself slow. **Where exactly the time goes was not profiled.**
- Peak concurrency was 43 of 50: tasks began finishing before the last ones started, which is consistent with the above.
- The engine here is `local` (the machine has no Docker). Container start-up (image pull, create, start) will add to
  `placement_to_start`; do not treat these numbers as Docker numbers.

## Recommendations

1. Measure `placement_to_start` with the Docker engine on a Docker host; it is the number users feel.
2. Let the agent start the tasks of one heartbeat concurrently rather than one after another (check the runtime
   loop first; this is a hypothesis).
3. Return pending assignments immediately on the next heartbeat when the queue is non-empty, and keep an adaptive
   interval so busy nodes poll faster.
4. Keep resource requests realistic: with correct reservations the scheduler already prevents oversubscription.
