# Context Sink API v1

Context Engine owns observation. It publishes the information needed by routines to Automation Engine on the local session bus. Automation Engine requests Unity control for commands and reads only the status of its own commands.

| Endpoint | Value |
| --- | --- |
| Bus | `io.github.MukhilDharan5.UnityAutomationEngine.Engine` |
| Path | `/io/github/MukhilDharan5/UnityAutomationEngine/Engine/Context` |
| Interface | `io.github.MukhilDharan5.UnityAutomationEngine.ContextSink1` |
| Allowed sender | Current unique owner of `io.github.MukhilDharan5.UnityContextEngine.Context1` |

## Provider flow

1. Own the Context Engine `Context1` name. Call the sink using that same D-Bus connection.
2. Subscribe to `RequirementsChanged(t)` before calling `GetRequirements() -> s`.
3. The reply contains `api_version`, `revision`, `fields`, and `lease_seconds`. Collect the supported requested fields.
4. Send a complete update using `PublishSnapshot(s) -> t` whenever data or requirements change. It returns the accepted stream revision.
5. Send a heartbeat before the lease expires; every 15 seconds is recommended. An identical packet with the same revision renews the lease. Increase the revision whenever its data changes.
6. Watch the automation bus owner. Publish again when Automation Engine starts or restarts. The stream revision may reset when the provider connection or Automation Engine service changes.

```json
{
  "api_version": 1,
  "revision": 1,
  "data": {
    "clock": {"time": "09:00", "day": "sat", "date": "2026-11-07"},
    "devices": {},
    "applications": [],
    "choices": {},
    "observer": {"status": "offline", "client": ""},
    "sources": {},
    "workload": "Coding"
  }
}
```

The first stream revision is at least 1. Updates replace the entire previous update atomically. Missing values become unknown. Publish only fields listed in `GetRequirements`. The packet limit is 512 KiB and values must be finite JSON data. Revisions increase independently of Context1's snapshot revision, including when the requested field set changes.

Provider disappearance clears live observations immediately. A 45-second gap also clears them. The next valid packet resumes observation. Readings, application lists, device state, and action choices come exclusively from this provider.

## Data fields

`clock` supplies local `time` (`HH:MM`), `day` (`mon` through `sun`), and `date` (`YYYY-MM-DD`). `applications` is a list of `{id,name,focus_id}` entries for application pickers. `workload`, `workload_names`, and `media_playing` are prepared by Context Engine. Other desktop fields follow Context1's field names.

`devices` maps paired IDs to `{id,name,connected,capabilities,state}`. `capabilities` maps feature names to `{status,reason}`. `state` contains the sanitized context fields required by the available triggers, such as battery, network, transport, sound, ringer, and phone connectivity. Context Engine clears private device observations on disconnect or permission loss.

`choices` maps paired device IDs to typed `{kind:[[value,label],…]}` pick lists used by the builder. `observer` reports Context Engine's Unity read connection using `{status,client,detail}` so the user can approve that reader when needed. Its read grant belongs to Context Engine's connection.

The sink validates the publisher's bus identity. It has no methods for granting Unity permissions or performing actions. The editor's separate private API continues to require its local session credential.
