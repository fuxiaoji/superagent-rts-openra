"""Campaign proposal boundary and spatial task bundles over the V7 runtime.

The boundary is an explicit development configuration, not model-authored code
or a task-demand production optimizer. Actual responses and Python sources are
preserved by the inherited recording path.
"""
from __future__ import annotations

from copy import deepcopy
import json

from .programmable_command_v7 import ProgrammableCoordinatorV7, messages_for as v7_messages_for
from .programmable_command_v5 import ProgrammableCoordinatorV5
from .bundle_kernel_v8 import BundleKernel


CAMPAIGN_STOCKS = dict(e1=18, e3=12, **{'1tnk': 2, '2tnk': 18, '3tnk': 18}, arty=5, v2rl=5, ftrk=2)
CAMPAIGN_BOUNDARY = dict(
    harvester_target=[6, 8], refinery_target=[3, 4], reserve=[0, 100],
    unit_stock_floors=CAMPAIGN_STOCKS, tech_level='advanced',
    semantics='five-key plans are proposals; shared campaign replenishment floors persist; faction filtering is unchanged')


def normalize_campaign_economy(proposal):
    """Normalize an already schema-validated proposal, returning an audit diff."""
    effective = deepcopy(proposal)
    for key, low, high in (('harvester_target', 6, 8), ('refinery_target', 3, 4), ('reserve', 0, 100)):
        effective[key] = max(low, min(high, proposal[key]))
    effective['tech_level'] = 'advanced'
    for kind, floor in CAMPAIGN_STOCKS.items():
        effective['unit_targets'][kind] = max(floor, proposal['unit_targets'].get(kind, 0))
    clamps = []
    for key in ('harvester_target', 'refinery_target', 'reserve', 'tech_level'):
        if effective[key] != proposal[key]:
            clamps.append(dict(field=key, requested=proposal[key], effective=effective[key]))
    for kind in CAMPAIGN_STOCKS:
        if effective['unit_targets'][kind] != proposal['unit_targets'].get(kind):
            clamps.append(dict(field='unit_targets.' + kind, requested=proposal['unit_targets'].get(kind),
                               effective=effective['unit_targets'][kind]))
    return effective, clamps


class ProgrammableCoordinatorV8(ProgrammableCoordinatorV7):
    """Keep actual programs and leases; admit only spatially ready assaults."""

    def __init__(self, architecture='multi', wake='periodic', scripts=True, authority='macro', *, lease_seconds=10.):
        super().__init__(architecture, wake, scripts, authority, lease_seconds=lease_seconds)
        self._bundle_kernel = BundleKernel()
        self._bundle_runtime = {}
        self._bundle_actions = {}
        effective, _ = normalize_campaign_economy(self._economy_baseline)
        self._economy_baseline = effective
        self.economy.set_plan(effective)
        self._campaign_economy = dict(origin='campaign_default', requested=deepcopy(effective),
                                      effective=deepcopy(effective), clamps=[])

    def _enforce_economy(self, proposal, now, origin, *, record=True):
        effective, clamps = normalize_campaign_economy(proposal)
        self.economy.set_plan(effective)
        if record:
            previous = self._campaign_economy
            changed = previous['requested'] != proposal or previous['effective'] != effective
            self._campaign_economy = dict(origin=origin, requested=deepcopy(proposal),
                                          effective=deepcopy(effective), clamps=clamps)
            if changed:
                self._python_receipt('campaign_economy_normalized', 'logistics', now,
                                     **deepcopy(self._campaign_economy))
        return effective

    def apply_response(self, request, response, obs, now):
        result = super().apply_response(request, response, obs, now)
        if result['accepted'] and self.authority == 'macro' and 'logistics' in result['applied_plan']:
            requested = deepcopy(result['applied_plan']['logistics'])
            effective = self._enforce_economy(requested, now, 'accepted_model_plan')
            self._economy_baseline = deepcopy(effective)
            result['requested_plan'] = deepcopy(result['applied_plan'])
            result['applied_plan']['logistics'] = deepcopy(effective)
            result['campaign_economy'] = deepcopy(self._campaign_economy)
        return result

    def _evaluate(self, role, now):
        previous_eval = self._python_last_eval.get(role)
        super()._evaluate(role, now)
        if role == 'logistics' and self.authority == 'macro':
            meta = self._python_meta.get(role, {})
            evaluated = self._python_last_eval.get(role) != previous_eval
            if evaluated and meta.get('enabled') and 'last_output' in meta:
                self._enforce_economy(meta['last_output']['plan'], now, 'model_python_output')
            else:
                # Also covers DSL changes and runtime fallback before production.
                current = self.economy.snapshot()['plan']
                self._enforce_economy(current, now, 'shared_runtime',
                                      record=current != self._campaign_economy['effective'])

    def _task_commands(self, pb, now):
        units = self.tactics._combat(self.view)
        previous = deepcopy(self._bundle_runtime)
        for task_id, child in self._task_skills.items():
            if task_id in previous:
                previous[task_id]['phase'] = child.phase
        runtime, actions = self._bundle_kernel.reconcile(
            self._tasks, list(units.values()), self.view['buildings'], now,
            previous_runtime=previous, map_info=self.view['map_info'])
        self._bundle_runtime, self._bundle_actions = runtime, actions
        commands, assigned, direct_ids = [], set(), set()
        for task in self._tasks:
            task_id = task['task_id']
            ids = set(task['unit_ids']) & set(units)
            assigned.update(ids)
            skill = task.get('skill', 'direct')
            action = actions[task_id]
            if skill == 'direct' or task['mode'] in {'hold', 'retreat'}:
                commands.extend(self._direct_commands(task, units, pb, now))
                direct_ids.update(ids)
                self._progress(task, units, now)
            else:
                subview = self._subview(ids)
                child = self._child(task, subview, now)
                if action['action'] == 'gather':
                    # Do not tick the main assault while assembling: its shared
                    # early-scout policy would otherwise create another scout.
                    child.phase = 'rally'
                    if action['gather_target'] is not None:
                        gather = dict(task, mode='defend', target=action['gather_target'])
                        commands.extend(self._direct_commands(gather, units, pb, now))
                        direct_ids.update(ids)
                    self._progress(task, units, now, child)
                else:
                    if runtime[task_id]['state'] == 'ACTIVE':
                        # V8 owns attrition admission. Give the old skill only
                        # physically arrived members and a rolling live baseline,
                        # so its original .55 survival veto cannot contradict the
                        # kernel's current-force continuation/recovery decision.
                        arrived = ((set(runtime[task_id]['committed_ids']) & ids)
                                   - set(runtime[task_id]['inbound_ids']))
                        inbound = ids - arrived
                        runtime[task_id]['activation_baseline_ids'] = (
                            sorted(arrived) if action.get('newly_active') else
                            deepcopy(previous.get(task_id, {}).get('activation_baseline_ids', sorted(arrived))))
                        runtime[task_id]['skill_loss_baseline_semantics'] = 'rolling arrived cohort; bundle kernel owns attrition admission'
                        child.loss_baseline = set(arrived)
                        if child.phase not in {'attack', 'siege'}:
                            child.phase = 'attack'
                        if action.get('newly_active'):
                            child.committed = set(arrived)
                        if inbound and runtime[task_id]['anchor'] is not None:
                            # The spatial kernel retains a fractional centroid;
                            # the engine command contract requires integer cells.
                            point = [int(round(value)) for value in runtime[task_id]['anchor']]
                            reinforcement = dict(task, unit_ids=sorted(inbound), mode='defend',
                                                 target=point)
                            commands.extend(self._direct_commands(reinforcement, units, pb, now))
                            direct_ids.update(inbound)
                        subview = self._subview(arrived)
                        command_ids = arrived
                    else:
                        command_ids = ids
                    if action.get('newly_active'):
                        child.last_sent.clear()
                        # A resumed approach is a new navigation leg; retain
                        # campaign intelligence without carrying a stale timer.
                        if hasattr(child, '_sweep_best_distance'):
                            child._sweep_best_distance = None
                            child._sweep_progress_time = now
                    commands.extend(c for c in child.tick(subview, pb, now) if c.actor_id in command_ids)
                    self._progress(task, units, now, child)
                runtime[task_id]['phase'] = child.phase
            progress = self._task_progress[task_id]
            progress['bundle_state'] = runtime[task_id]['state']
            progress['bundle_ready_counts'] = deepcopy(runtime[task_id].get('ready_counts', {}))
            if action['action'] == 'gather':
                progress['blocked_readiness'] = runtime[task_id].get('blocked_reason')
        self._task_orders = {uid: order for uid, order in self._task_orders.items() if uid in direct_ids}
        return commands, assigned

    def micro_context(self):
        # Bypass V6's old child-phase-only formation selection. A regrouping
        # child can still have a historical committed cohort.
        context = ProgrammableCoordinatorV5.micro_context(self)
        own = set(self.tactics._combat(self.view)) if self.view else set()
        candidates = []
        for task in self._tasks:
            task_id = task['task_id']
            child = self._task_skills.get(task_id)
            runtime = self._bundle_runtime.get(task_id, {})
            if (task.get('skill') == 'assault' and task['mode'] == 'attack' and child
                    and self._bundle_actions.get(task_id, {}).get('action') == 'execute'
                    and child.phase in {'attack', 'siege'}):
                current = (set(runtime.get('committed_ids', task['unit_ids']))
                           - set(runtime.get('inbound_ids', [])))
                candidates.append(set(child.committed) & set(task['unit_ids']) & own & current)
        candidates = [ids for ids in candidates if ids]
        if candidates:
            context['cohort_ids'] = sorted(max(candidates, key=lambda ids: (len(ids), tuple(sorted(ids)))))
        return context

    def _campaign_state(self):
        return dict(boundary=deepcopy(CAMPAIGN_BOUNDARY), **deepcopy(self._campaign_economy))

    def program_state(self, role, now):
        state = super().program_state(role, now)
        state.update(bundle_runtime=deepcopy(self._bundle_runtime), campaign_economy=self._campaign_state())
        return state

    def build_request(self, role, now):
        request = super().build_request(role, now)
        request['state'].update(execution_version='rush-programmable-v8',
                                bundle_runtime=deepcopy(self._bundle_runtime), campaign_economy=self._campaign_state())
        contract = request['python_program_contract']
        contract['state_fields'].extend(['bundle_runtime', 'campaign_economy'])
        contract.update(economy_proposal_boundary=deepcopy(CAMPAIGN_BOUNDARY),
                        skill_execution='persistent shared skill; assault waits for spatial bundle launch, rechecks continuation and regroups before recovery')
        return request

    def snapshot(self):
        state = super().snapshot()
        state['execution_version'] = 'rush-programmable-v8'
        state['python_runtime'].update(bundle_runtime=deepcopy(self._bundle_runtime),
                                       campaign_economy=self._campaign_state())
        return state


def messages_for(request):
    messages = v7_messages_for(request)
    messages[0]['content'] += (
        '\nV8 CAMPAIGN BOUNDARY overrides earlier economy/assault descriptions. The regular five-key logistics plan and '
        'Python logistics plan are PROPOSALS. On every accepted plan and Python evaluation the shared executor immediately '
        'uses harvesters6..8, refineries3..4, reserve0..100, advanced tech, and replenishment stock floors '
        'e1:18/e3:12/1tnk:2/2tnk:18/3tnk:18/arty:5/v2rl:5/ftrk:2 (normal faction filtering). '
        'You may request higher stocks, choose goals and allocate real units to concurrent tasks, but cannot silently reduce '
        'these campaign capabilities. campaign_economy records your requested versus effective values and clamps. '
        'This is a declared development permission boundary, not an optimal production compiler. '
        'bundle_runtime is legal spatial feedback: assigned/inbound is NOT arrived and combat-ready. '
        'An assault first gathers a real mixed force; ACTIVE continuation checks the current frontline after transfers; '
        'REGROUP preserves its objective/checkpoint and recovers with a smaller viable force. Main assault does not auto-scout '
        'while gathering. Use at most ONE cheap recon unit initially, at most two after total combat army>=10; '
        'recon tasks MUST use skill:"recon",mode:"attack", never mode:"scout". '
        'Do not answer blocked/impossible composition by waiting forever or merely lowering an execution constraint: '
        'revise task purpose, assignment, skill, target or cancel it; use wake:true for your own role when new reasoning is needed. '
        'When nearby own units have searched an old target and no current enemy contact remains there, revise that stale goal '
        'or use assault target:null for legal ongoing exploration; do not pin the army indefinitely to a historical point. '
        'Typed JSON fields and enums are supplied. Keep useful Python concise, preferably under3500 UTF8 bytes (hard limit6144), '
        'rather than repeating isinstance/default checks on every known dictionary. Keep stable task IDs and short real condition '
        'branches. No unsupported fields or API methods. Raw source is recorded exactly as returned. '
        'Current contracts remain unchanged: do not invent task demand/priority/patch fields that are not in the schema.')
    messages[1]['content'] = json.dumps(request, separators=(',', ':'))
    return messages
