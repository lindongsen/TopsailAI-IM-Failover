---
maintainer: AI
author: DawsonLin
workspace: .
ProjectFolder: .
ProjectRootFolder: .
ProjectCode: TOPSAILAI_WEIXIN_FAILOVER
programming_language: python
---

# Engineering Contract

## Purpose

This document defines the boundaries of the IM failover component: the one-way
coordination seam between the primary and the secondary, the boundary between
this component and the IM listener service it starts and stops, and the seam
between this component and one IM's provider implementation.

## Boundary map

| Seam | Side A | Side B | Direction | Contract owner |
|---|---|---|---|---|
| S-01 | Primary host | Secondary host | Primary to secondary only | This component |
| S-02 | This component | IM listener service | Component to listener | This component |
| S-03 | This component | One IM provider | Component to provider | This component |

## S-01 Primary to secondary coordination seam

The seam is **one-way**. The primary initiates every exchange; the secondary
never calls back and never probes the primary. This is not a design preference
but a measured property of the deployment: on 2026-11-26 the primary reached the
secondary on a non-SSH port, while the secondary reached the primary on no port
at all.

Transport class: HTTP over the management network, one request per exchange,
bounded by a short timeout. The endpoint binds one management address, never
every interface.

### Exchanged semantics

Two operations, both initiated by the primary:

- **Heartbeat.** The primary reports that it is alive. The secondary records the
  arrival time and changes no state when it is already in `standby`.
- **Permission request.** The primary asks whether it may run its listener. The
  secondary answers with its current state.

The response always carries the same three facts: the current state, the time of
the last accepted heartbeat, and whether the caller may run. The state is exactly
one of:

| State | Meaning | May the primary run? |
|---|---|---|
| `active` | The secondary is serving WeChat | No |
| `stopping` | The secondary is releasing the bot and has not finished | No |
| `standby` | The secondary is not serving and holds nothing | Yes |

`stopping` exists because stopping the bridge is not instantaneous. The listener
finishes an in-flight long poll before it exits, and the service unit allows a
bounded stop timeout. Reporting `standby` before the service has actually stopped
would let the primary start while the secondary still polls, which is exactly the
double-poller condition this seam exists to prevent.

### Authentication

Every request carries a shared secret. A request without it, or with a wrong
value, is rejected and changes no state. The secret is configuration, never a
constant in source, and it is never logged.

A rejected request is not a state transition. It must not be able to force the
secondary into `active` by suppressing heartbeats, which is why the secret is
required rather than optional.

### Error behavior

- A malformed or unauthenticated request is rejected with an error and changes
  no state.
- A request that arrives while the secondary is transitioning is answered with
  the current state, never with a guess about the state it is moving toward.
- The secondary never infers the primary's health from anything except the
  arrival time of an accepted heartbeat.

### Timeout and retry principle

The primary retries a failed heartbeat at the configured interval and never
treats one failure as a state change. The secondary declares the primary absent
only after a configured failure window has elapsed with no accepted heartbeat,
and that window is measured from the last accepted heartbeat, not from the last
attempted one.

### Compatibility rule

The response shape is a compatibility commitment: adding a field is allowed,
removing or renaming one is not. The state vocabulary is closed; a new state
requires a coordinated change on both hosts, because an unknown state must be
treated as "not permitted" by the primary.

## S-02 Failover component to bridge service boundary

This component starts and stops `topsailai-weixin.service` and owns the connect
marker the bridge reads at startup. It does not manage the agent, the bot token,
the poll cursor, or the bridge socket.

Direction: this component to the bridge service, through the service manager for
start, stop and active state, and through one file for the connect gate.

Exchanged semantics: start, stop, observe active state, and the presence or
absence of the connect marker. Nothing else.

The connect marker is the bridge's own S-10 seam seen from this side. The bridge
owns reading it; this component owns writing it, because this component is the
one that knows which host is serving. The marker carries no content, so its
existence is the whole signal: present means the listener does not log in or poll
WeChat, absent means it does. The bridge reads the marker once at startup, so
this component changes it immediately before it starts, restarts, or stops the
service, and never while the service is running and already connected.

### Required semantics

- The component decides **when** the bridge runs; the bridge decides **how** it
  runs. No bridge configuration is rewritten by this component.
- A stop releases the bot, not the agent. The bridge distinguishes a restart from
  an operator stop by an explicit marker, and only `scripts/stop.sh` writes that
  marker. This component therefore stops the service without one, so the bridge
  reads the exit as a restart and preserves the agent: the target record survives
  and the next listener start adopts the live process. Writing the marker here
  would make a failover stand-down indistinguishable from an operator stop and
  would terminate an agent that is mid-task.
- A start must be confirmed by observing the service become active. A submitted
  start is not a running service.
- The component never signals a bridge or agent process directly, never reads
  the bridge's private state files to infer liveness, and never opens the bridge
  socket.
- The connect marker is a gate, not bridge configuration. Writing it is not
  rewriting bridge configuration: the bridge's own settings stay untouched, and
  the marker is the one file this component owns on the bridge's side.
- The marker is removed **before** a start and written **before** a stop, because
  the bridge reads it once at startup. A marker removed after the listener is
  already running has no effect, and a marker written after it has stopped leaves
  the next start connecting.
- A host that is not serving keeps the marker present even when it never started
  the service, because an operator or a boot-time start would otherwise log in to
  WeChat on a host that holds nothing.
- A start whose marker cannot be removed is refused rather than attempted: a
  listener that comes up disconnected while this host reports it serves would
  claim the bot and serve nothing. A start that fails closes the marker again.
- A service that is already active while the marker was present is **restarted**,
  not started. The running listener read the marker at its own startup and never
  connected, and a start on an active unit is a no-op, so a plain start would
  leave this host reporting that it serves while the listener serves nothing. A
  restart writes no explicit-stop marker, so the agent survives it.
- A stop whose marker cannot be written still stops the service. Releasing the
  bot is the safety-critical half; a listener left polling is the double-poll this
  component exists to prevent. The failure is logged as an error.

### Error behavior

- A failed start is reported and retried; it never produces a `standby` answer,
  because the secondary would then claim it holds nothing while it holds the
  bot.
- A failed stop is reported and retried; the state stays `stopping` until the
  service is observed inactive.
- A service that is already in the desired state is not an error.
- A marker that cannot be written or removed is reported with the path and the
  error, and never silently treated as success. The gate fails **closed** on the
  side that matters: a host that cannot open the gate refuses to start, and a
  host that cannot close it still stops the service.
- Creating an existing marker and removing an absent one are both no-ops, so
  every marker operation is idempotent and a retry after a partial failure is
  safe.

### Ownership and invariants

- The bridge service is **not** enabled at boot on either host. Boot-time
  ownership belongs to this component, because an enabled bridge would poll
  before any permission decision was made.
- Exactly one host may have the bridge service active at a time, except during
  the bounded partition window described below.
- The secondary's answer is the only authority the primary consults before
  starting. The primary does not consult its own history, a cached answer, or a
  local file.
- A stand-down requires two independent facts: the secondary denies permission,
  **and** the primary cannot reach the WeChat API host. The secondary's claim
  alone never stops a host that can still serve, because the claim is the only
  evidence that the secondary is serving and it can be wrong.
- The local reachability check is an observation, never an authorisation. It can
  prevent a stand-down; it can never cause a start. Starting still requires the
  secondary's permission, so the check cannot reintroduce the double-poll this
  seam exists to prevent.
- The reachability check fails closed. A check that cannot run is treated as "this
  host cannot prove it can serve", which permits a stand-down. This is the
  opposite direction from the heartbeat rule, and deliberately so: a missing
  heartbeat must not stop the serving host, while a missing reachability proof
  must not authorise serving.
- The secondary yields the bot as soon as a heartbeat proves the primary is
  alive. Yielding is an obligation, not a courtesy: the primary may keep serving
  on its own reachability evidence even while the secondary claims to be serving,
  so a secondary that refused to yield would leave two pollers on one bot account
  for as long as the disagreement lasted. The secondary therefore enters
  `stopping` on the heartbeat itself and reports `standby` only after the bridge
  is observed inactive.
- The connect marker is present exactly while this host is not serving. The
  coordinator closes it when it starts and whenever it settles into `standby`,
  and opens it only immediately before a start. The marker path is configuration
  with no default, because the bridge resolves its own state directory and a
  guessed path would point at a file the listener never reads.
- The marker is per host. Each host writes its own state directory's marker, so
  the two hosts never share one file and a host that is not serving cannot open
  the gate for the host that is.

### Accepted degradation

Availability outranks strict single-owner safety by explicit decision. When the
secondary is unreachable, the primary starts and keeps serving. The accepted
consequence is that a partition can leave both hosts polling until the partition
heals, at which point the secondary stops and the primary continues. This
component must therefore log the degraded start clearly, so the condition is
visible rather than silent.

## S-03 Failover component to IM provider seam

One IM's failover behaviour lives in one provider. The provider owns every
IM-specific part: the listener controller (service control plus whatever gate
that IM needs), the reachability probe, and the three decisions — fail over,
fail back, stand down. The coordinator and the primary loop own the state
machine, the logging and the coordination seam; they never name an IM.

Direction: this component calls the provider. The provider never calls back into
the state machine and never starts a thread of its own.

Exchanged semantics: build a listener controller from configuration, build a
reachability probe from configuration, and answer three questions — may the
secondary take over after this much silence, must the secondary yield the bot in
this state, and must the primary stand down given this permission answer and this
reachability result.

### Required semantics

- The provider is selected by configuration, one name per IM. An unset name
  resolves to the default provider, so an existing deployment keeps its
  behaviour; a name that resolves to nothing is a startup error that lists the
  available providers.
- A provider is stateless. Configuration is passed to its builders, so one
  instance serves any number of hosts and its decision rules are testable
  without a configuration.
- The provider decides **when** to fail over and **when** to fail back; the
  coordinator decides **what** the state machine does about it. A provider that
  needs a different lease, a different service manager, or a different rule
  implements the same interface and changes nothing else.
- The provider's listener controller is the whole "who may serve" gate for that
  IM. A provider whose IM needs no connect marker returns a controller that
  implements the same three operations without one; the coordinator does not
  branch on which IM it is talking to.
- The provider's reachability probe is an observation, never an authorisation,
  and it fails closed, exactly as S-02 requires of the WeChat probe.
- Adding an IM means adding one provider module and one import line in the
  provider package. No coordinator, primary loop, or configuration-validation
  change is required.
- A provider module that is not listed in the package allowlist fails the
  package check, because a missing provider module makes the packaged component
  fail to import its own registry.

### Error behavior

- An unknown provider name is a startup error, never a silent fallback to the
  default provider.
- A provider that raises while building its listener or probe fails the role's
  startup; the component does not continue with a partially built provider.
- A provider's decision method returns a boolean and never raises for a normal
  input; a rule that cannot be evaluated is a defect in the provider, not a
  state the coordinator handles.

### Ownership and invariants

- The provider owns the IM-specific rules; the coordinator owns the state
  machine. Neither duplicates the other's decision.
- The provider never reads the environment. Configuration reaches it through the
  validated configuration object, so the environment boundary stays at the entry
  point.
- The provider never logs a state transition; the coordinator logs every
  transition, so the journal reads the same whichever provider is selected.
- The default provider is WeChat, and its rules are the ones this component
  shipped with: fail over after the failure window plus the takeover delay, fail
  back as soon as a heartbeat proves the primary is alive, and stand down only
  when the secondary denies permission and this host cannot reach the IM service.

## Forbidden crossings

- No secondary-to-primary request of any kind, including health probes.
- No direct process signalling of the bridge or the agent.
- No reading of the bridge's private state files to infer liveness.
- No opening of the bridge socket.
- No rewriting of bridge configuration by this component.
- No marker change that leaves a running listener out of step with the gate: the
  bridge reads the marker once at startup, so a marker changed while the service
  runs must be followed by a restart, and a marker changed with no restart has no
  effect on the running listener.
- No marker path shared between the two hosts, and no marker path defaulted in
  code: the bridge resolves its own state directory, so a guessed path would
  leave the listener connecting while this host believes the gate is closed.
- No unauthenticated state transition.
- No `standby` answer while the bridge service is active or stopping.
- No coordination endpoint bound to every interface.
- No reachability probe against any host other than the one configured WeChat API
  host, and no port range or scan. The probe is one TCP connection to one
  configured host and port.
- No credential, token, request body, or bot traffic in a reachability probe. It
  proves the path, not the identity.
- No reachability probe without the configured minimum interval. An unthrottled
  probe would let a flapping secondary turn this host into a repeated connector
  against a third party's host, which is unacceptable from a cloud address.
