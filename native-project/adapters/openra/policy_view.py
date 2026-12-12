"""Construct the restricted observation passed to a policy.

Map name and geometry are assumed public before play. Enemy lists still rely on
engine-side true visibility filtering; this function cannot establish visibility.
"""

_UNIT = ('actor_id', 'type', 'cell_x', 'cell_y', 'pos_x', 'pos_y',
         'hp_percent', 'is_idle', 'is_building', 'speed', 'can_attack')
_ENEMY = ('actor_id', 'type', 'cell_x', 'cell_y', 'pos_x', 'pos_y', 'hp_percent')
_BUILDING = ('actor_id', 'type', 'cell_x', 'cell_y', 'pos_x', 'pos_y', 'hp_percent')
_OWN_BUILDING = _BUILDING + ('is_producing', 'production_progress', 'producing_item', 'can_produce')
_ECONOMY = ('cash', 'ore', 'power_provided', 'power_drained', 'resource_capacity', 'harvester_count')
_PRODUCTION = ('queue_type', 'item', 'progress', 'remaining_ticks', 'remaining_cost', 'paused')


def _fields(obj, names):
    if obj is None:
        return {}
    result = {}
    for name in names:
        if hasattr(obj, name):
            value = getattr(obj, name)
            if name == 'can_produce':
                value = list(value)
            result[name] = value
    return result


def sanitize_observation(obs) -> dict:
    """Return only explicitly permitted fields, copying all collections."""
    view = _fields(obs, ('tick', 'episode_id', 'done', 'result'))
    view['economy'] = _fields(getattr(obs, 'economy', None), _ECONOMY)
    view['map_info'] = _fields(getattr(obs, 'map_info', None), ('width', 'height', 'map_name'))
    for name, fields in (('units', _UNIT), ('buildings', _OWN_BUILDING),
                         ('production', _PRODUCTION), ('visible_enemies', _ENEMY),
                         ('visible_enemy_buildings', _BUILDING)):
        view[name] = [_fields(item, fields) for item in getattr(obs, name, ())]
    view['available_production'] = list(getattr(obs, 'available_production', ()))
    return view
