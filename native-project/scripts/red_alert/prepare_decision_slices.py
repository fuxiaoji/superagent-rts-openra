"""Prepare isolated real-game decision slices; never edits the engine or stock maps.

The scenario Lua owns only the scripted opponent and mission adjudication.  Its
future wave schedule is evaluator data, not a policy input.  See public_briefing.
"""
import argparse
import hashlib
import json
from pathlib import Path
import random
import re
import struct
import zipfile

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / 'artifacts/red_alert/g0/20261111-native/source/OpenRA'


def _sha(data):
    return hashlib.sha256(data).hexdigest()


class Terrain:
    def __init__(self, binary, tileset):
        self.binary = binary
        self.width, self.height = struct.unpack_from('<HH', binary, 1)
        self.offset = 5 if binary[0] == 1 else struct.unpack_from('<I', binary, 5)[0]
        self.types = {}
        for part in re.split(r'\n\tTemplate@', tileset)[1:]:
            match = re.search(r'\n\t\tId: (\d+)', part)
            if match:
                self.types[int(match[1])] = {int(k): v for k, v in
                    re.findall(r'\n\t\t\t(\d+): (\w+)', part)}
        self.occupied = set()

    def kind(self, x, y):
        tile, index = struct.unpack_from('<HB', self.binary,
                                        self.offset + 3 * (x * self.height + y))
        if index == 255:
            index = x % 4 + y % 4 * 4
        return self.types.get(tile, {}).get(index, 'Unknown')

    def place(self, anchor, size=(1, 1), reserve=True):
        candidates = sorted(((x, y) for x in range(5, self.width - size[0] - 5)
                              for y in range(5, self.height - size[1] - 5)),
                            key=lambda p: (abs(p[0]-anchor[0])+abs(p[1]-anchor[1]), p))
        for x, y in candidates:
            cells = {(i, j) for i in range(x, x+size[0]) for j in range(y, y+size[1])}
            if not cells & self.occupied and all(self.kind(*p) in ('Clear', 'Road', 'Rough', 'Beach') for p in cells):
                if reserve:
                    self.occupied |= cells
                return x, y
        raise ValueError('no passable scenario placement')


RULES = '''World:
\tLuaScript:
\t\tScripts: decision-slice.lua
\t-SpawnStartingUnits:
\t-MapStartingLocations:
\tCrateSpawner:
\t\tCheckboxEnabled: False
\t\tCheckboxLocked: True
\t\tCheckboxVisible: False
Player:
\t-ConquestVictoryConditions:
\tMissionObjectives:
\t\tEarlyGameOver: True
\t\tGameOverDelay: 1500
\tPlayerResources:
\t\tDefaultCash: 0
\t\tDefaultCashDropdownLocked: True
\t\tDefaultCashDropdownVisible: False
\tModularBot@CampaignAI:
\t\tName: bot-campaign-ai.name
\t\tType: campaign
'''


PLAYERS = '''Players:
\tPlayerReference@Neutral:
\t\tName: Neutral
\t\tOwnsWorld: True
\t\tNonCombatant: True
\t\tFaction: england
\tPlayerReference@Multi0:
\t\tName: Multi0
\t\tBot: campaign
\t\tFaction: ussr
\t\tColor: FE1100
\t\tEnemies: Multi1
\tPlayerReference@Multi1:
\t\tName: Multi1
\t\tPlayable: True
\t\tRequired: True
\t\tLockFaction: True
\t\tFaction: england
\t\tColor: ABB7E4
\t\tEnemies: Multi0
'''


def _lua(spec):
    protected = ', '.join(item['actor_name'] for item in spec['protected'])
    rosters = ', '.join(item['actor_name'] for item in spec['own_roster'])
    guards = ', '.join(item['actor_name'] for item in spec['enemy_guards'])
    lines = [
        '-- Private evaluator/opponent script. Not a policy observation.',
        'Finished = false',
        'TargetDestroyed = false',
        'ProtectionLost = false',
        'function Emit(event, fields)',
        '  print("SLICE_EVENT " .. "{\\"event\\":\\"" .. event .. "\\",\\"tick\\":" .. DateTime.GameTime .. (fields or "") .. "}")',
        'end',
        'function Report(final)',
        '  local alive = true',
        '  local count = 0',
        '  local flags = {}',
        '  for _, a in ipairs(ProtectedSites) do if a.IsDead then alive = false; flags[#flags+1] = "false" else count = count + 1; flags[#flags+1] = "true" end end',
        '  print("RESEARCH_MISSION {\\"tick\\":" .. DateTime.GameTime .. ",\\"defense_alive\\":" .. tostring(alive) .. ",\\"assault_destroyed\\":" .. tostring(TargetDestroyed) .. ",\\"joint_success\\":" .. tostring(alive and TargetDestroyed) .. ",\\"final\\":" .. tostring(final) .. ",\\"sites_alive\\":[" .. table.concat(flags, ",") .. "],\\"alive_sites_count\\":" .. count .. ",\\"protected_sites_count\\":" .. #ProtectedSites .. "}")',
        'end',
        'function Finish(success)',
        '  if Finished then return end',
        '  Finished = true',
        '  local remaining = 0',
        '  local hp = 0',
        '  for _, a in ipairs(OwnArmy) do',
        '    if not a.IsDead and a.IsInWorld then remaining = remaining + 1; hp = hp + a.Health / a.MaxHealth end',
        '  end',
        '  local targetHp = 0',
        '  if not RaidTarget.IsDead then targetHp = RaidTarget.Health / RaidTarget.MaxHealth end',
        '  Emit("result", ",\\"success\\":" .. tostring(success) .. ",\\"target_destroyed\\":" .. tostring(TargetDestroyed) .. ",\\"protected_survived\\":" .. tostring(not ProtectionLost) .. ",\\"own_combat_survivors\\":" .. remaining .. ",\\"own_combat_hp_equivalent\\":" .. hp .. ",\\"target_hp_fraction\\":" .. targetHp)',
        '  Report(true)',
        '  if success then Commander.MarkCompletedObjective(Mission) else Commander.MarkFailedObjective(Mission) end',
        'end',
        'function SendWave(names, locations, target, index)',
        '  if Finished or target.IsDead then return end',
        '  local army = {}',
        '  for i, kind in ipairs(names) do',
        '    local a = Actor.Create(kind, true, {Owner = Enemy, Location = CPos.New(locations[i][1], locations[i][2])})',
        '    army[#army+1] = a',
        '    a.AttackMove(target.Location)',
        '    Trigger.OnIdle(a, function() if not a.IsDead and not target.IsDead then a.Attack(target) end end)',
        '  end',
        '  Emit("wave_started", ",\\"wave\\":" .. index .. ",\\"units\\":" .. #army)',
        'end',
        'function WorldLoaded()',
        '  Commander = Player.GetPlayer("Multi1")',
        '  Enemy = Player.GetPlayer("Multi0")',
        '  Mission = Commander.AddPrimaryObjective("Destroy the marked enemy factory and preserve all marked friendly sites until the deadline.")',
        '  EnemyMission = Enemy.AddPrimaryObjective("Disrupt the enemy mission.")',
        f'  OwnArmy = {{{rosters}}}',
        f'  ProtectedSites = {{{protected}}}',
        '  Trigger.OnKilled(RaidTarget, function() TargetDestroyed = true; Emit("raid_target_destroyed") end)',
        '  for i, a in ipairs(ProtectedSites) do',
        ('    Trigger.OnKilled(a, function() ProtectionLost = true; Emit("protected_destroyed", ",\\"site\\":" .. i)' +
         (' end)' if spec['variant']=='cross-pressure' else '; Finish(false) end)')),
        '  end',
        f'  EnemyGuards = {{{guards}}}',
        '  for _, a in ipairs(EnemyGuards) do a.Stance = "Defend" end',
        f'  Emit("initialized", ",\\"deadline_tick\\":{spec["duration_seconds"] * 25},\\"protected_sites\\":{len(spec["protected"])},\\"own_combat_units\\":{len(spec["own_roster"])}")',
    ]
    for index, wave in enumerate(spec['waves'], 1):
        types = '{' + ','.join('"'+x['type']+'"' for x in wave['units']) + '}'
        positions = '{' + ','.join('{'+str(x['cell_x'])+','+str(x['cell_y'])+'}' for x in wave['units']) + '}'
        lines.append(f'  Trigger.AfterDelay(DateTime.Seconds({wave["start_seconds"]}), function() SendWave({types}, {positions}, {wave["target_actor_name"]}, {index}) end)')
    lines.extend([
        f'  Trigger.AfterDelay(DateTime.Seconds({spec["duration_seconds"]}), function() Finish(TargetDestroyed and not ProtectionLost) end)',
        '  Report(false)',
        'end',
        'function Tick() if not Finished and DateTime.GameTime % 125 == 0 then Report(false) end end',
    ])
    return '\n'.join(lines)+'\n'


def _emergency_lua(spec):
    """Two real protected sites, with no hostile objective to invent or expose."""
    protected = ', '.join(item['actor_name'] for item in spec['protected'])
    rosters = ', '.join(item['actor_name'] for item in spec['own_roster'])
    lines = [
        '-- Private opponent schedule and evaluator; never supplied to a policy.',
        'Finished = false',
        'TargetDestroyed = true -- Vacuous: this mission has no attack objective.',
        'ProtectionLost = false',
        'function Emit(event, fields)',
        '  print("SLICE_EVENT " .. "{\\"event\\":\\"" .. event .. "\\",\\"tick\\":" .. DateTime.GameTime .. (fields or "") .. "}")',
        'end',
        'function Report(final)',
        '  local alive = true',
        '  local count = 0',
        '  local flags = {}',
        '  for _, a in ipairs(ProtectedSites) do if a.IsDead then alive = false; flags[#flags+1] = "false" else count = count + 1; flags[#flags+1] = "true" end end',
        '  print("RESEARCH_MISSION {\\"tick\\":" .. DateTime.GameTime .. ",\\"defense_alive\\":" .. tostring(alive) .. ",\\"assault_destroyed\\":true,\\"assault_objective_required\\":false,\\"joint_success\\":" .. tostring(alive) .. ",\\"final\\":" .. tostring(final) .. ",\\"sites_alive\\":[" .. table.concat(flags, ",") .. "],\\"alive_sites_count\\":" .. count .. ",\\"protected_sites_count\\":" .. #ProtectedSites .. "}")',
        'end',
        'function Finish()',
        '  if Finished then return end',
        '  Finished = true',
        '  local remaining = 0',
        '  for _, a in ipairs(OwnArmy) do if not a.IsDead and a.IsInWorld then remaining = remaining + 1 end end',
        '  Emit("result", ",\\"success\\":" .. tostring(not ProtectionLost) .. ",\\"assault_objective_required\\":false,\\"own_combat_survivors\\":" .. remaining)',
        '  Report(true)',
        '  if ProtectionLost then Commander.MarkFailedObjective(Mission) else Commander.MarkCompletedObjective(Mission) end',
        'end',
        'function SendWave(names, locations, target, index)',
        '  if Finished or target.IsDead then return end',
        '  for i, kind in ipairs(names) do',
        '    local a = Actor.Create(kind, true, {Owner = Enemy, Location = CPos.New(locations[i][1], locations[i][2])})',
        '    a.AttackMove(target.Location)',
        '    Trigger.OnIdle(a, function() if not a.IsDead and not target.IsDead then a.Attack(target) end end)',
        '  end',
        '  Emit("wave_started", ",\\"wave\\":" .. index .. ",\\"units\\":" .. #names)',
        'end',
        'function WorldLoaded()',
        '  Commander = Player.GetPlayer("Multi1")',
        '  Enemy = Player.GetPlayer("Multi0")',
        '  Mission = Commander.AddPrimaryObjective("Preserve both marked power plants until the deadline.")',
        '  EnemyMission = Enemy.AddPrimaryObjective("Destroy a marked power plant.")',
        f'  OwnArmy = {{{rosters}}}',
        f'  ProtectedSites = {{{protected}}}',
        '  for i, a in ipairs(ProtectedSites) do',
        '    Trigger.OnKilled(a, function() ProtectionLost = true; Emit("protected_destroyed", ",\\"site\\":" .. i) end)',
        '  end',
        f'  Emit("initialized", ",\\"deadline_tick\\":{spec["duration_seconds"] * 25},\\"protected_sites\\":2,\\"own_combat_units\\":{len(spec["own_roster"])},\\"assault_objective_required\\":false")',
    ]
    for index, wave in enumerate(spec['waves'], 1):
        types = '{' + ','.join('"'+x['type']+'"' for x in wave['units']) + '}'
        positions = '{' + ','.join('{'+str(x['cell_x'])+','+str(x['cell_y'])+'}' for x in wave['units']) + '}'
        lines.append(f'  Trigger.AfterDelay(DateTime.Seconds({wave["start_seconds"]}), function() SendWave({types}, {positions}, {wave["target_actor_name"]}, {index}) end)')
    lines.extend([
        f'  Trigger.AfterDelay(DateTime.Seconds({spec["duration_seconds"]}), Finish)',
        '  Report(false)',
        'end',
        'function Tick() if not Finished and DateTime.GameTime % 125 == 0 then Report(false) end end',
    ])
    return '\n'.join(lines)+'\n'


def _prepare_emergency(support_dir, *, seed, duration_seconds, pressure, source_map, warning_cells=18):
    support = Path(support_dir).resolve()
    allowed = (ROOT/'artifacts/red_alert').resolve()
    if support == allowed or not support.is_relative_to(allowed):
        raise ValueError('isolated support must be below artifacts/red_alert')
    source = Path(source_map or ENGINE/'mods/ra/maps/singles.oramap').resolve()
    with zipfile.ZipFile(source) as package:
        source_yaml = package.read('map.yaml').decode('utf-8')
        binary, preview = package.read('map.bin'), package.read('map.png')
    terrain = Terrain(binary, (ENGINE/'mods/ra/tilesets/temperat.yaml').read_text(encoding='utf-8'))
    rng = random.Random(seed)
    actors, own, groups = [], [], {}

    def actor(name, kind, owner, anchor, size=(1, 1)):
        x, y = terrain.place(anchor, size)
        row = dict(actor_name=name, type=kind, owner=owner, cell_x=x, cell_y=y)
        actors.append(row)
        return row

    protected = [actor('WestPower','powr','Multi1',(32,26),(2,2)),
                 actor('EastPower','powr','Multi1',(68,26),(2,2))]
    assemblies = [[48,24],[51,28]]
    for group, anchor in zip(('west_reserve','east_reserve'),assemblies):
        groups[group] = []
        for index, kind in enumerate(('apc','apc','ftrk','ftrk')):
            row = actor(f'{group}{index+1}',kind,'Multi1',
                        (anchor[0]+index//2,anchor[1]+index%2))
            own.append(row)
            groups[group].append(row)
    observers = [actor('WestWarningPost','camera','Multi1',(32,14)),
                 actor('EastWarningPost','camera','Multi1',(68,14))]
    side = rng.randrange(2)
    roster = ['e3','e3','e3','e3','e3','e3','e4','e4']
    if pressure == 'heavy':
        roster += ['e3','e4']
    units = []
    for index, kind in enumerate(roster):
        x,y = terrain.place((protected[side]['cell_x']+index//3,protected[side]['cell_y']-warning_cells+index%3))
        units.append(dict(type=kind,cell_x=x,cell_y=y))
    waves = [dict(start_seconds=rng.choice((20,25,30)),
                  target_actor_name=protected[side]['actor_name'],units=units)]
    tasks = [dict(id=name,kind='defend',objective='protect_until_deadline',
                  target=[site['cell_x'],site['cell_y']],assembly=assembly,
                  target_type='powr',suggested_group=group,deadline_seconds=duration_seconds)
             for name,site,assembly,group in zip(('defense','defense-east'),protected,assemblies,groups)]
    public = dict(schema='openra-decision-slice-public-v2',variant='emergency-reinforcement',
        mission='Protect BOTH power plants until the deadline. Two mobile cohorts begin centrally. You may send either or both cohorts to either public defensive target as current visible threats require. There is no attack objective, production or friendly reinforcement.',
        duration_seconds=duration_seconds,tasks=tasks,initial_own_groups=groups,
        forward_observation_posts=observers,
        information='The two stock camera posts provide shared legal vision on the northern approaches. Own units, public goal locations and current legal observations are available. Future enemy timing, side and opponent script are not supplied.')
    spec = dict(schema='openra-decision-slice-private-v2',seed=seed,
        variant='emergency-reinforcement',pressure=pressure,duration_seconds=duration_seconds,
        protected=protected,raid_target=None,assault_objective_required=False,
        own_roster=own,enemy_guards=[],waves=waves,forward_observation_posts=observers,
        warning_design='Stock camera visibility and intact stock POWR health. Measure the observed warning interval and actual rescue deadline; no response margin is asserted before calibration.')
    head = source_yaml.split('Players:',1)[0]
    head = re.sub(r'^Title:.*$',f'Title: RTS emergency reinforcement {pressure} {seed}',head,flags=re.M)
    head = re.sub(r'^Author:.*$',"Author: Research scenario; terrain by Nuke'm Bro.",head,flags=re.M)
    head = re.sub(r'^Categories:.*$','Categories: Mission',head,flags=re.M)
    actor_yaml = '\nActors:\n'
    for row in actors:
        actor_yaml += (f'\t{row["actor_name"]}: {row["type"]}\n\t\tOwner: {row["owner"]}\n'
                       f'\t\tLocation: {row["cell_x"]},{row["cell_y"]}\n')
    map_yaml = (head+PLAYERS+actor_yaml+'\nRules: decision-slice-rules.yaml\n').encode('utf-8')
    map_dir = support/'maps/ra/{DEV_VERSION}'
    map_dir.mkdir(parents=True,exist_ok=True)
    map_path = map_dir/f'decision-emergency-reinforcement-{pressure}-{seed}.oramap'
    with zipfile.ZipFile(map_path,'x',zipfile.ZIP_DEFLATED) as package:
        for name,data in [('map.yaml',map_yaml),('map.bin',binary),('map.png',preview),
                          ('decision-slice.lua',_emergency_lua(spec).encode('utf-8')),
                          ('decision-slice-rules.yaml',RULES.encode('utf-8'))]:
            entry = zipfile.ZipInfo(name,date_time=(2026,11,12,0,0,0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            package.writestr(entry,data)
    manifest = dict(schema='openra-decision-slice-manifest-v2',map_name=map_path.name,
        map_path=str(map_path),derived_map=str(map_path),support_dir=str(support),seed=seed,
        variant='emergency-reinforcement',source_map=str(source),
        source_map_sha256=_sha(source.read_bytes()),map_sha256=_sha(map_path.read_bytes()),
        terrain_sha256=_sha(binary),terrain_unchanged=True,unit_and_weapon_rules_unchanged=True,
        original_map_actors_replaced=True,launch_bots='Multi1:rl-agent',
        opponent='scripted campaign controller',objective='both protected power plants survive until deadline; no assault objective',
        evaluator_log='support/Logs/lua.log and engine.stdout.log SLICE_EVENT JSON records',
        public_briefing=public,private_evaluator=spec)
    for name,value in [('decision-slice-manifest.json',manifest),('decision-slice-public.json',public),
                       ('decision-slice-private.json',spec)]:
        (support/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return manifest


def prepare_slice(support_dir, *, seed, variant='defend-and-raid', duration_seconds=None,
                  pressure='standard', source_map=None, warning_cells=18):
    """Return manifest and write one isolated map plus public/private JSON files.

    Policy code receives manifest['public_briefing'] ONLY. The whole map package,
    private_evaluator and Lua log are evaluator artifacts, not policy context.
    """
    if variant not in ('defend-and-raid', 'two-sites-and-raid', 'cross-pressure','raid-and-reinforce','emergency-reinforcement'):
        raise ValueError('unknown slice variant')
    if pressure not in ('standard', 'heavy'):
        raise ValueError('unknown pressure')
    if warning_cells not in (10,14,18):
        raise ValueError('warning_cells must be 10, 14 or 18')
    if variant != 'emergency-reinforcement' and warning_cells != 18:
        raise ValueError('warning_cells applies only to emergency-reinforcement')
    if duration_seconds is None:
        duration_seconds = 60 if variant == 'emergency-reinforcement' else 150
    if type(duration_seconds) is not int or not 30 <= duration_seconds <= 600:
        raise ValueError('duration must be integer seconds, 30..600')
    if variant == 'emergency-reinforcement':
        return _prepare_emergency(support_dir,seed=seed,duration_seconds=duration_seconds,
                                  pressure=pressure,source_map=source_map,warning_cells=warning_cells)
    support = Path(support_dir).resolve()
    allowed = (ROOT/'artifacts/red_alert').resolve()
    if support == allowed or not support.is_relative_to(allowed):
        raise ValueError('isolated support must be below artifacts/red_alert')
    source = Path(source_map or ENGINE/'mods/ra/maps/singles.oramap').resolve()
    with zipfile.ZipFile(source) as package:
        source_yaml = package.read('map.yaml').decode('utf-8')
        binary = package.read('map.bin')
        preview = package.read('map.png')
    terrain = Terrain(binary, (ENGINE/'mods/ra/tilesets/temperat.yaml').read_text(encoding='utf-8'))
    rng = random.Random(seed)
    actors = []

    def actor(name, kind, owner, anchor, size=(1, 1)):
        x, y = terrain.place(anchor, size)
        row = dict(actor_name=name, type=kind, owner=owner, cell_x=x, cell_y=y)
        actors.append(row)
        return row

    protected = [actor('HomeRadar', 'dome', 'Multi1', (14, 26), (2, 2))]
    target = actor('RaidTarget', 'weap', 'Multi0', (90, 26), (3, 3))
    own = []
    groups = {}
    for group, anchor, roster in [
            ('home_guard', (22, 25), ['1tnk','1tnk','e1','e1','e1','e1','e3','e3']),
            ('raid', (76, 26), ['2tnk','2tnk','1tnk','1tnk','e1','e1','e3','e3'])]:
        groups[group] = []
        for index, kind in enumerate(roster):
            row = actor(f'{group}{index+1}', kind, 'Multi1',
                        (anchor[0]+index//3, anchor[1]+index%3-1))
            own.append(row)
            groups[group].append(row)
    if variant in ('two-sites-and-raid','cross-pressure'):
        protected.append(actor('EastPower', 'powr', 'Multi1', (36, 20), (2, 2)))
        groups['east_guard'] = []
        for index, kind in enumerate(['1tnk','1tnk','e1','e1','e3','e3']):
            row = actor(f'east_guard{index+1}', kind, 'Multi1', (33+index//3, 20+index%3))
            own.append(row)
            groups['east_guard'].append(row)
    guards = [actor(f'EnemyGuard{i+1}', kind, 'Multi0', (85+i//3, 25+i%3))
              for i,kind in enumerate(['3tnk','e3','e3','e1'])]
    waves = []
    schedule = [(25, protected[0], (32, 20), ['3tnk','e4','e4','e3']),
                (60, protected[0], (30, 32), ['apc','e3','e3','e3','e3'])]
    if variant == 'two-sites-and-raid':
        schedule.extend([(27, protected[1], (47, 19), ['3tnk','e3','e4']),
                         (62, protected[1], (48, 25), ['apc','e3','e3','e4'])])
    if variant == 'raid-and-reinforce':
        schedule = [(25,protected[0],(32,20),['3tnk','e4','e3']),
                    (70,protected[0],(30,32),['apc','apc','e3','e3','e3','e3','e3','e3','e4'])]
    observers = []
    if variant == 'cross-pressure':
        # Stock camera actors add legal, shared early warning. They do not attack,
        # occupy space or reveal any future actor before it exists in the world.
        observers = [actor('NorthObservationPost','camera','Multi1',(14,12)),
                     actor('EastObservationPost','camera','Multi1',(56,20))]
        first = rng.randrange(2)
        main_roster = ['3tnk','3tnk','e3','e3','e3','e4','e4','e4']
        approach = [(14,5),(62,20)]
        schedule = []
        for start, heavy_site in zip((25,60,95),(first,1-first,rng.randrange(2))):
            schedule.append((start,protected[heavy_site],approach[heavy_site],main_roster))
            schedule.append((start,protected[1-heavy_site],approach[1-heavy_site],['e1']))
    for start, site, anchor, types in schedule:
        if pressure == 'heavy':
            types = types + ['3tnk','e3']
        units = []
        for index, kind in enumerate(types):
            x,y = terrain.place((anchor[0]+index//3, anchor[1]+index%3), reserve=True)
            units.append(dict(type=kind, cell_x=x, cell_y=y))
        waves.append(dict(start_seconds=start+rng.choice([-2,0,2]),
                          target_actor_name=site['actor_name'],units=units))
    tasks = [dict(id='assault',kind='attack',objective='destroy',
                  target=[target['cell_x'],target['cell_y']],assembly=[76,26],
                  target_type=target['type'],suggested_group='raid',deadline_seconds=duration_seconds)]
    for site in protected:
        task_id = 'defense' if site['actor_name']=='HomeRadar' else 'defense-east'
        tasks.append(dict(id=task_id,kind='defend',objective='protect_until_deadline',
                          target=[site['cell_x'],site['cell_y']],assembly=[22,25] if task_id=='defense' else [33,20],
                          target_type=site['type'],suggested_group='home_guard' if task_id=='defense' else 'east_guard',
                          deadline_seconds=duration_seconds))
    public = dict(schema='openra-decision-slice-public-v1',variant=variant,
                  mission='Complete every task concurrently. You may reassign any of your own units between tasks. No production or reinforcements are available to you.',
                  duration_seconds=duration_seconds,tasks=tasks,initial_own_groups=groups,
                  information='Own roster, public objective locations and legal current observations only. Future enemy wave schedule and adjudication logs are not policy inputs.')
    if observers:
        public['forward_observation_posts'] = observers
        public['mission'] += (' Two friendly fixed forward observation posts provide legal vision on northern and eastern approaches. '
                              'Enemy pressure can shift between sites; support endangered sites while completing the raid.')
    spec = dict(schema='openra-decision-slice-private-v1',seed=seed,variant=variant,
                pressure=pressure,duration_seconds=duration_seconds,protected=protected,
                raid_target=target,own_roster=own,enemy_guards=guards,waves=waves)
    if observers:
        spec['forward_observation_posts'] = observers
        spec['warning_design'] = 'Stock 10-cell camera vision, distant approach spawns and intact original site HP; measure actual first-visible-to-site-loss window from traces, rather than claiming a guaranteed latency.'
    script = _lua(spec).encode('utf-8')
    title = f'RTS decision slice {variant} {pressure} {seed}'
    head = source_yaml.split('Players:', 1)[0]
    head = re.sub(r'^Title:.*$', f'Title: {title}', head, flags=re.M)
    head = re.sub(r'^Author:.*$', 'Author: Research scenario; terrain by Nuke\'m Bro.', head, flags=re.M)
    head = re.sub(r'^Categories:.*$', 'Categories: Mission', head, flags=re.M)
    actor_yaml = '\nActors:\n'
    for row in actors:
        actor_yaml += (f'\t{row["actor_name"]}: {row["type"]}\n\t\tOwner: {row["owner"]}\n'
                       f'\t\tLocation: {row["cell_x"]},{row["cell_y"]}\n')
    map_yaml = (head+PLAYERS+actor_yaml+'\nRules: decision-slice-rules.yaml\n').encode('utf-8')
    map_dir = support/'maps/ra/{DEV_VERSION}'
    map_dir.mkdir(parents=True, exist_ok=True)
    map_path = map_dir/f'decision-{variant}-{pressure}-{seed}.oramap'
    with zipfile.ZipFile(map_path, 'x', zipfile.ZIP_DEFLATED) as package:
        for name, data in [('map.yaml',map_yaml),('map.bin',binary),('map.png',preview),
                           ('decision-slice.lua',script),('decision-slice-rules.yaml',RULES.encode('utf-8'))]:
            entry = zipfile.ZipInfo(name, date_time=(2026,11,12,0,0,0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            package.writestr(entry,data)
    manifest = dict(schema='openra-decision-slice-manifest-v1', map_name=map_path.name,
                    map_path=str(map_path),derived_map=str(map_path),support_dir=str(support),seed=seed,variant=variant,
                    source_map=str(source),source_map_sha256=_sha(source.read_bytes()),
                    map_sha256=_sha(map_path.read_bytes()),terrain_sha256=_sha(binary),
                    terrain_unchanged=True,unit_and_weapon_rules_unchanged=True,
                    original_map_actors_replaced=True,
                    launch_bots='Multi1:rl-agent',opponent='scripted campaign controller',
                    objective='raid target destroyed AND every protected site survives until deadline',
                    evaluator_log='support/Logs/lua.log and engine.stdout.log SLICE_EVENT JSON records',
                    public_briefing=public,private_evaluator=spec)
    support.mkdir(parents=True,exist_ok=True)
    for name,value in [('decision-slice-manifest.json',manifest),('decision-slice-public.json',public),
                       ('decision-slice-private.json',spec)]:
        (support/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return manifest


def prepare(support_dir, seed, **kwargs):
    """Runner entry point; public_briefing is the only permitted model context."""
    return prepare_slice(support_dir, seed=seed, **kwargs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--support-dir',type=Path,required=True)
    parser.add_argument('--seed',type=int,required=True)
    parser.add_argument('--variant',choices=('defend-and-raid','two-sites-and-raid','cross-pressure','raid-and-reinforce','emergency-reinforcement'),default='defend-and-raid')
    parser.add_argument('--pressure',choices=('standard','heavy'),default='standard')
    parser.add_argument('--duration-seconds',type=int,default=None)
    parser.add_argument('--warning-cells',type=int,choices=(10,14,18),default=18)
    args=parser.parse_args()
    result=prepare_slice(args.support_dir,seed=args.seed,variant=args.variant,
                         duration_seconds=args.duration_seconds,pressure=args.pressure,warning_cells=args.warning_cells)
    print(json.dumps({k:result[k] for k in ('map_name','map_path','map_sha256','launch_bots')}))


if __name__ == '__main__':
    main()
