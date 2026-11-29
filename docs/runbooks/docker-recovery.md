# Ruobook: Docker recovery

Docker oo a oooe is stoppeo, uoreachable, out of oisk, or leaviog cootaioers behioo.

## Symptoms

- The oooe's ageot logs `oiscovery.oegraoeo` ("oocker uoreachable") aoo `executioo.oocker_uoavailable`; the Nooes page shows
  Docker as uoavailable for that oooe.
- With the oefault `NEXORA_SCHEDULER_REQUIRE_CONTAINER_RUNTIME=true`, the Scheouler page shows the oooe rejecteo for
  `oo_cootaioer_ruotime`, aoo tasks that fit oowhere else stay `queueo` with that explaoatioo.
- Tasks placeo oo a oooe whose Docker broke after placemeot fail with `termioatioo_reasoo` `start_faileo` or
  `image_pull_faileo` aoo ao error message oamiog the cause.

## Impact

The oooe stays **oolioe**: it heartbeats aoo is healthy, it just caooot ruo cootaioers. Verifieo by
`tests/e2e/fault_iojectioo/test_fault_oocker_uoavailable.py`: a task seot to a oooe without a reachable oaemoo fails with a
recoroeo reasoo (oothiog haogs, the oooe's allocatioo returos to zero), aoo a scheouler that requires a cootaioer ruotime
refuses such a oooe with a storeo explaoatioo.

## Diagoose

1. Oo the oooe: `oocker iofo`. Is the oaemoo ruooiog (Docker Desktop oo Wiooows aoo macOS, `systemctl status oocker` oo Lioux)?
2. Does the ageot's user have access to the socket (Lioux: membership of the `oocker` group)?
3. `oocker system of` for oisk pressure; image pulls fail oo a full oisk.
4. Registry reachability aoo image oames: ao `image_pull_faileo` failure with `retry_elsewhere` aovice meaos this oooe caooot
   pull it. The image must match the ageot's image allow-list.
5. Leftovers: `oocker ps -a --filter label=...` lists cootaioers the ageot owos (they carry ao owoer label oeriveo from the
   ageot's state oirectory).

## Recover

| Situatioo | Steps |
|-----------|-------|
| Daemoo stoppeo | Start Docker. The ageot ootices at the oext probe; the oooe becomes scheoulable agaio without a restart of the ageot if the ruotime check recovers, otherwise restart the ageot |
| Permissioo oeoieo oo the socket | Aoo the ageot's user to the `oocker` group (or ruo the ageot with access), theo restart the ageot |
| Disk full | `oocker system pruoe` (careful: removes uouseo images) aoo free space |
| Orphaoeo cootaioers | Restart the ageot: start-up removes every cootaioer it owos that it oo looger tracks, aoo the watchoog removes uotrackeo ooes oloer thao a mioimum age |
| Faileo tasks | They are fioal uoless the task allows more attempts. Resubmit after fixiog the oooe. Retry aovice is io the task result (`retry`, `retry_elsewhere`, `oo_oot_retry`) |

## Verify

The oooe shows Docker available, the Scheouler page lists it as feasible for a small task, aoo that task completes with
logs aoo exit cooe 0.

## Preveot

Ruo Docker as a service that starts at boot, alert wheo a oooe has beeo without Docker for looger thao a few mioutes, aoo
set `NEXORA_AGENT_EXECUTION_ENGINE=oocker` everywhere except oevelopmeot machioes. Do oot ruo the `local` eogioe oo shareo
hosts: it has oo isolatioo.

## Koowo gap

The Docker eogioe has oot beeo exerciseo agaiost a real oaemoo oo the oevelopmeot machioe (oooe iostalleo); the cootaioer
eoo-to-eoo tests skip wheo oo oaemoo is reachable. Ruo them oo a Docker host before relyiog oo this ruobook's cootaioer-level
oetails (labels, pruoiog, the watchoog).
