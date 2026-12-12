"""Small, budget-reserving DeepSeek JSON decision provider.

This module deliberately exposes no arbitrary endpoint setting. A budget run is
claimed exclusively for the lifetime of the provider; reservations are durable
before network dispatch so crashes and uncertain failures cannot be retried for
free. The reservation is conservative under the configured token bounds/prices,
not a guarantee of the provider's final invoice.
"""
import json
import math
import os
from pathlib import Path
import tempfile
import threading
import time
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


API_URL = 'https://api.deepseek.com/chat/completions'
API_HOST = 'api.deepseek.com'
ALLOWED_MODELS = {'deepseek-flash', 'deepseek-v4-pro'}
MAX_TIMEOUT_SECONDS = 55
MAX_RESPONSE_BYTES = 1_048_576
MAX_REQUEST_BYTES = 120_000
INPUT_MARGIN_TOKENS = 256


class ProviderError(RuntimeError):
    """Safe-to-display provider failure; never includes response or key data."""

    def __init__(self, message, error_code=None):
        super().__init__(message)
        self.error_code = error_code


def _positive_number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'{name} must be a finite positive number')
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f'{name} must be a finite positive number')
    return value


def _strict_int(value, name, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError(f'{name} must be an integer >= {minimum}')
    return value


class DeepSeekProvider:
    """Callable adapter returning only the model's parsed structured decision.

    Required config keys: model, reasoning_effort, max_tokens,
    input_price_cny_per_million, output_price_cny_per_million, max_requests,
    max_cost_cny, timeout_seconds. Unlimited caps require the explicit
    authorization='unbounded_until_first_framework_match' and both caps null.
    Transport signature: transport(url, headers, body, timeout, max_bytes).
    """

    def __init__(self, config, ledger_path, transport=None, environ=None):
        self.config = dict(config)
        self.model = self.config.get('model')
        if self.model not in ALLOWED_MODELS:
            raise ValueError('model must be a currently supported DeepSeek model')
        effort = self.config.get('reasoning_effort')
        if effort not in ('none', 'low', 'medium', 'high'):
            raise ValueError('reasoning_effort is invalid')
        self.max_tokens = _strict_int(self.config.get('max_tokens'), 'max_tokens')
        if self.max_tokens > 8192:
            raise ValueError('max_tokens exceeds provider hard limit')
        authorization = self.config.get('authorization')
        request_cap, cost_cap = self.config.get('max_requests'), self.config.get('max_cost_cny')
        self._unbounded = (authorization in ('unbounded_until_first_framework_match',
                                             'unbounded_framework_research_development')
                           and request_cap is None and cost_cap is None)
        if (request_cap is None or cost_cap is None or 'authorization' in self.config) and not self._unbounded:
            raise ValueError('null caps require explicit unbounded authorization')
        if self._unbounded:
            self.max_requests = None
            self.max_cost = None
        else:
            self.max_requests = _strict_int(request_cap, 'max_requests')
            self.max_cost = _positive_number(cost_cap, 'max_cost_cny')
        self.input_price = _positive_number(
            self.config.get('input_price_cny_per_million'), 'input_price_cny_per_million')
        self.output_price = _positive_number(
            self.config.get('output_price_cny_per_million'), 'output_price_cny_per_million')
        self.timeout = _strict_int(self.config.get('timeout_seconds'), 'timeout_seconds')
        if self.timeout > MAX_TIMEOUT_SECONDS:
            raise ValueError('timeout_seconds exceeds hard limit')
        self.response_format = self.config.get('response_format', 'json_object')
        if self.response_format not in ('json_object', 'tool_calls'):
            raise ValueError('response_format must be json_object or tool_calls')

        env = os.environ if environ is None else environ
        self._key = env.get('DEEPSEEK_API_KEY')
        if not isinstance(self._key, str) or not self._key.strip():
            raise ProviderError('DEEPSEEK_API_KEY is not configured')
        self._transport = transport or self._https_transport
        self._ledger_path = Path(ledger_path).resolve()
        self._claim_path = self._ledger_path.with_name(self._ledger_path.name + '.claim')
        self._lock = threading.Lock()
        self._closed = False
        self._claim_fd = None
        self._claim_exclusive()
        try:
            self._budget_config = {
                'model': self.model, 'reasoning_effort': effort, 'max_tokens': self.max_tokens,
                'input_price_cny_per_million': self.input_price,
                'output_price_cny_per_million': self.output_price,
                'max_requests': self.max_requests, 'max_cost_cny': self.max_cost,
                'timeout_seconds': self.timeout, 'response_format': self.response_format}
            if self._unbounded:
                self._budget_config['authorization'] = authorization
            if self._ledger_path.exists():
                self._ledger = json.loads(self._ledger_path.read_text(encoding='utf-8'))
                self._validate_ledger(self._ledger)
                if self._ledger.get('budget_config') != self._budget_config:
                    raise ProviderError('budget ledger configuration mismatch')
            else:
                self._ledger = {'schema': 'deepseek-budget-ledger-v2', 'calls': 0,
                                'reserved_fee_estimate_cny': 0.0,
                                'usage_fee_estimate_cny': 0.0,
                                'overrun_fee_estimate_cny': 0.0,
                                'budget_config': self._budget_config,
                                'records': [], 'closed': False}
                self._save_ledger()
            if self._ledger.get('closed') is True:
                raise ProviderError('budget ledger is closed; use a new run ledger')
        except Exception:
            self.close()
            raise

    @staticmethod
    def _https_transport(url, headers, body, timeout, max_bytes):
        class RejectRedirects(HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, response_headers, new_url):
                raise ProviderError('provider redirect rejected')

        req = Request(url, data=body, headers=headers, method='POST')
        # The host registry proxy can be a dead local stub (for example
        # 127.0.0.1:7877); a provider run must not depend on it. Keep the
        # redirect rejection but force a direct connection.
        opener = build_opener(ProxyHandler({}), RejectRedirects())
        with opener.open(req, timeout=timeout) as response:
            if response.geturl() != API_URL or response.geturl().split('/')[2] != API_HOST:
                raise ProviderError('provider endpoint mismatch')
            raw = response.read(max_bytes + 1)
        return raw

    def _claim_exclusive(self):
        self._ledger_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._claim_fd = os.open(str(self._claim_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.write(self._claim_fd, str(os.getpid()).encode('ascii'))
            os.fsync(self._claim_fd)
        except FileExistsError:
            raise ProviderError('budget run is already claimed') from None

    def _validate_ledger(self, ledger):
        if (not isinstance(ledger, dict) or ledger.get('schema') != 'deepseek-budget-ledger-v2'
                or type(ledger.get('calls')) is not int or ledger['calls'] < 0
                or not isinstance(ledger.get('records'), list)):
            raise ProviderError('budget ledger is invalid')
        for field in ('reserved_fee_estimate_cny', 'usage_fee_estimate_cny', 'overrun_fee_estimate_cny'):
            value = ledger.get(field)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ProviderError('budget ledger is invalid')

    def _save_ledger(self):
        self._ledger_path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix='.deepseek-ledger-', dir=str(self._ledger_path.parent))
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                json.dump(self._ledger, handle, ensure_ascii=True, separators=(',', ':'), allow_nan=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self._ledger_path)
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass

    def _estimate_input_tokens(self, body):
        # One token per UTF-8 byte is intentionally conservative; add fixed margin.
        return len(body) + INPUT_MARGIN_TOKENS

    def _reserve_cost(self, input_tokens):
        return (input_tokens * self.input_price + self.max_tokens * self.output_price) / 1_000_000

    def __call__(self, decision_input):
        if self.response_format == 'tool_calls':
            messages, tools = self._tool_request(decision_input)
            payload = {'model': self.model, 'messages': messages, 'stream': False,
                       'max_tokens': self.max_tokens, 'reasoning_effort': self.config['reasoning_effort'],
                       'tools': tools, 'tool_choice': 'auto'}
            return self._execute_payload(payload, {tool['function']['name'] for tool in tools})

        # Keep the legacy JSON mode deliberately unchanged, while preventing a
        # tool transcript from accidentally being treated as an ordinary prompt.
        if isinstance(decision_input, dict) and 'tools' in decision_input:
            raise ValueError('tools require response_format=tool_calls')
        if isinstance(decision_input, list) and any(
                isinstance(item, dict) and (item.get('role') == 'tool' or 'tool_calls' in item)
                for item in decision_input):
            raise ValueError('tool messages require response_format=tool_calls')
        if isinstance(decision_input, list) and all(
                isinstance(item, dict) and item.get('role') in ('system', 'user', 'assistant')
                and isinstance(item.get('content'), str) for item in decision_input):
            if not decision_input:
                raise ValueError('messages must not be empty')
            messages = decision_input
        else:
            if not isinstance(decision_input, (dict, list, str, int, float, bool)) and decision_input is not None:
                raise TypeError('decision input must be JSON serializable')
            messages = [{'role': 'user', 'content': json.dumps(decision_input, ensure_ascii=False,
                                                                separators=(',', ':'), allow_nan=False)}]
        payload = {'model': self.model, 'messages': messages, 'stream': False,
                   'max_tokens': self.max_tokens, 'response_format': {'type': 'json_object'},
                   'reasoning_effort': self.config['reasoning_effort']}
        return self._execute_payload(payload)

    def _execute_payload(self, payload, allowed_tool_names=None):
        """Serialize, reserve, dispatch once, settle or retain the reservation."""
        body = json.dumps(payload, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
        if len(body) > MAX_REQUEST_BYTES:
            raise ProviderError('request exceeded size limit')
        input_tokens = self._estimate_input_tokens(body)
        reserve = self._reserve_cost(input_tokens)
        with self._lock:
            if self._closed:
                raise ProviderError('provider is closed')
            if self._ledger.get('access_failure_http_status'):
                raise ProviderError('provider access failed; further dispatch is stopped')
            if self.max_requests is not None and self._ledger['calls'] >= self.max_requests:
                raise ProviderError('request limit reached')
            committed = (self._ledger['reserved_fee_estimate_cny']
                         + self._ledger['usage_fee_estimate_cny'])
            if self._ledger['overrun_fee_estimate_cny'] > 0:
                raise ProviderError('estimated fee exceeded configured budget')
            if self.max_cost is not None and committed + reserve > self.max_cost:
                raise ProviderError('cost reserve exceeds configured budget')
            index = self._ledger['calls']
            self._ledger['calls'] += 1
            self._ledger['reserved_fee_estimate_cny'] += reserve
            self._ledger['records'].append({'call': index + 1, 'model': self.model,
                'estimated_input_tokens': input_tokens, 'max_output_tokens': self.max_tokens,
                'reserved_cny': reserve, 'status': 'reserved', 'latency_seconds': None,
                'usage': None, 'served_model': None, 'finish_reason': None})
            self._save_ledger()
        started = time.monotonic()
        observed_usage = None
        data = None
        try:
            raw = self._transport(API_URL,
                {'Authorization': 'Bearer ' + self._key, 'Content-Type': 'application/json'},
                body, self.timeout, MAX_RESPONSE_BYTES)
            if not isinstance(raw, (bytes, bytearray)):
                raise ProviderError('transport returned invalid response')
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ProviderError('response exceeded size limit')
            data = json.loads(bytes(raw).decode('utf-8'))
            observed_usage = self._extract_usage(data)
            decision, usage, served, finish = self._parse_response(data, allowed_tool_names)
        except Exception as exc:
            elapsed = time.monotonic() - started
            with self._lock:
                record = self._ledger['records'][index]
                update = {'status': 'unknown_failure', 'latency_seconds': elapsed}
                if data is not None:
                    update['response_shape'] = self._response_shape(data)
                    update['shape_error'] = getattr(exc, 'error_code', None) or 'response_parse_error'
                if isinstance(exc, HTTPError):
                    update['http_status'] = int(exc.code)
                    if int(exc.code) in (401, 402, 403, 404, 429):
                        self._ledger['access_failure_http_status'] = int(exc.code)
                if observed_usage is not None:
                    update['observed_usage'] = observed_usage
                    update['observed_usage_fee_estimate_cny'] = self._fee(observed_usage)
                record.update(**update)
                self._save_ledger()
            if isinstance(exc, ProviderError):
                raise
            if isinstance(exc, HTTPError):
                raise ProviderError('DeepSeek HTTP '+str(int(exc.code))+'; reserve retained') from None
            # Do not leak HTTP error bodies, URLs, headers, key, or arbitrary exception text.
            if isinstance(exc, (TimeoutError, URLError, HTTPError, OSError)):
                raise ProviderError('DeepSeek request failed or timed out; reserve retained') from None
            raise ProviderError('DeepSeek response was invalid; reserve retained') from None

        elapsed = time.monotonic() - started
        actual = self._fee(usage)
        with self._lock:
            record = self._ledger['records'][index]
            self._ledger['reserved_fee_estimate_cny'] -= reserve
            self._ledger['usage_fee_estimate_cny'] += actual
            committed = (self._ledger['reserved_fee_estimate_cny']
                         + self._ledger['usage_fee_estimate_cny'])
            self._ledger['overrun_fee_estimate_cny'] = (
                max(0.0, committed - self.max_cost) if self.max_cost is not None else 0.0)
            record.update(status='settled', latency_seconds=elapsed, usage=usage,
                          served_model=served, finish_reason=finish,
                          usage_fee_estimate_cny=actual)
            self._save_ledger()
        return decision

    @staticmethod
    def _parse_arguments_object(arguments):
        def unique_object(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError
                result[key] = value
            return result

        def reject_constant(_value):
            raise ValueError

        parsed = json.loads(arguments, object_pairs_hook=unique_object, parse_constant=reject_constant)
        if not isinstance(parsed, dict):
            raise ValueError
        return parsed

    @staticmethod
    def _validate_tool_calls(calls, allowed_names=None):
        if not isinstance(calls, list) or not calls or len(calls) > 16:
            raise ValueError
        ids = set()
        for call in calls:
            if (not isinstance(call, dict) or set(call) - {'id', 'type', 'function', 'index'}
                    or not {'id', 'type', 'function'}.issubset(call)):
                raise ValueError
            if 'index' in call and (type(call['index']) is not int or call['index'] < 0):
                raise ValueError
            call_id = call.get('id')
            if not isinstance(call_id, str) or not call_id.strip() or call_id in ids:
                raise ValueError
            ids.add(call_id)
            if call.get('type') != 'function':
                raise ValueError
            function = call.get('function')
            if not isinstance(function, dict) or set(function) != {'name', 'arguments'}:
                raise ValueError
            name, arguments = function.get('name'), function.get('arguments')
            if not isinstance(name, str) or not name.strip():
                raise ValueError
            if allowed_names is not None and name not in allowed_names:
                raise ValueError
            if not isinstance(arguments, str):
                raise ValueError
            DeepSeekProvider._parse_arguments_object(arguments)
        return ids

    @classmethod
    def _validate_schema(cls, schema, depth=0):
        if depth > 32 or not isinstance(schema, dict):
            raise ValueError
        allowed = {'type', 'properties', 'required', 'items', 'additionalProperties', 'enum',
                   'description', 'title', 'format', 'minimum', 'maximum', 'minLength',
                   'maxLength', 'pattern', 'minItems', 'maxItems', 'uniqueItems',
                   'oneOf', 'anyOf', 'allOf', 'nullable'}
        if any(not isinstance(key, str) or key not in allowed for key in schema):
            raise ValueError
        types = {'object', 'array', 'string', 'number', 'integer', 'boolean', 'null'}
        if 'type' in schema and schema['type'] not in types:
            raise ValueError
        if 'description' in schema and not isinstance(schema['description'], str):
            raise ValueError
        if 'title' in schema and not isinstance(schema['title'], str):
            raise ValueError
        if 'properties' in schema:
            props = schema['properties']
            if not isinstance(props, dict) or any(not isinstance(k, str) or not k for k in props):
                raise ValueError
            for child in props.values():
                cls._validate_schema(child, depth + 1)
        if 'required' in schema:
            required = schema['required']
            props = schema.get('properties', {})
            if (not isinstance(required, list) or any(not isinstance(k, str) for k in required)
                    or len(set(required)) != len(required) or not set(required).issubset(props)):
                raise ValueError
        if 'items' in schema:
            cls._validate_schema(schema['items'], depth + 1)
        if 'additionalProperties' in schema:
            extra = schema['additionalProperties']
            if type(extra) is not bool:
                cls._validate_schema(extra, depth + 1)
        for key in ('oneOf', 'anyOf', 'allOf'):
            if key in schema:
                alternatives = schema[key]
                if not isinstance(alternatives, list) or not alternatives:
                    raise ValueError
                for child in alternatives:
                    cls._validate_schema(child, depth + 1)
        if 'enum' in schema:
            enum = schema['enum']
            if not isinstance(enum, list) or not enum:
                raise ValueError
            json.dumps(enum, ensure_ascii=False, allow_nan=False)

    @classmethod
    def _tool_request(cls, value):
        try:
            if not isinstance(value, dict) or set(value) != {'messages', 'tools'}:
                raise ValueError
            messages, tools = value['messages'], value['tools']
            if not isinstance(messages, list) or not messages or not isinstance(tools, list) or len(tools) > 64:
                raise ValueError
            names = set()
            for tool in tools:
                if not isinstance(tool, dict) or set(tool) != {'type', 'function'} or tool.get('type') != 'function':
                    raise ValueError
                function = tool['function']
                if not isinstance(function, dict) or set(function) - {'name', 'description', 'parameters', 'strict'}:
                    raise ValueError
                name = function.get('name')
                if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name) or name in names:
                    raise ValueError
                names.add(name)
                if 'description' in function and not isinstance(function['description'], str):
                    raise ValueError
                if 'strict' in function and type(function['strict']) is not bool:
                    raise ValueError
                params = function.get('parameters')
                cls._validate_schema(params)
                if params.get('type') != 'object':
                    raise ValueError
            pending = set()
            seen_ids = set()
            for message in messages:
                if not isinstance(message, dict):
                    raise ValueError
                role = message.get('role')
                if role not in ('system', 'user', 'assistant', 'tool'):
                    raise ValueError
                if role in ('system', 'user'):
                    if (set(message) - {'role', 'content', 'name'} or not isinstance(message.get('content'), str)
                            or ('name' in message and not isinstance(message['name'], str)) or pending):
                        raise ValueError
                elif role == 'assistant':
                    if set(message) - {'role', 'content', 'name', 'tool_calls', 'reasoning_content'}:
                        raise ValueError
                    if 'content' not in message or (message['content'] is not None and not isinstance(message['content'], str)):
                        raise ValueError
                    if 'name' in message and not isinstance(message['name'], str):
                        raise ValueError
                    reasoning = message.get('reasoning_content')
                    if reasoning is not None and not isinstance(reasoning, str):
                        raise ValueError
                    if pending:
                        raise ValueError
                    if 'tool_calls' in message:
                        ids = cls._validate_tool_calls(message['tool_calls'], names)
                        if seen_ids.intersection(ids):
                            raise ValueError
                        seen_ids.update(ids)
                        pending = ids
                else:
                    if (set(message) - {'role', 'content', 'tool_call_id', 'name'}
                            or not {'role', 'content', 'tool_call_id'}.issubset(message)
                            or ('name' in message and not isinstance(message['name'], str))):
                        raise ValueError
                    call_id = message.get('tool_call_id')
                    if (not isinstance(message.get('content'), str) or not isinstance(call_id, str)
                            or call_id not in pending):
                        raise ValueError
                    pending.remove(call_id)
            if pending:
                raise ValueError
            # Validate the complete request is JSON-serializable before reservation.
            json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
            return messages, tools
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            raise ValueError('tool request schema is invalid') from None

    def _parse_response(self, data, allowed_tool_names=None):
        if self.response_format == 'tool_calls':
            return self._parse_tool_response(data, allowed_tool_names)
        try:
            if not isinstance(data, dict) or not isinstance(data.get('choices'), list) or len(data['choices']) != 1:
                raise ValueError
            choice = data['choices'][0]
            if choice.get('finish_reason') != 'stop':
                raise ValueError
            if 'tool_calls' in choice.get('message', {}) or choice['message'].get('tool_calls'):
                raise ValueError
            message = choice['message']
            if not isinstance(message.get('content'), str) or not message['content'].strip():
                raise ValueError
            decision = json.loads(message['content'])
            if not isinstance(decision, dict) or not decision:
                raise ValueError
            usage = self._extract_usage(data)
            if usage is None:
                raise ValueError
            p, c = usage['prompt_tokens'], usage['completion_tokens']
            if c > self.max_tokens:
                raise ValueError
            served, finish = data.get('model'), choice.get('finish_reason')
            if not isinstance(served, str) or not isinstance(finish, str):
                raise ValueError
            return decision, {'prompt_tokens': p, 'completion_tokens': c}, served, finish
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            raise ProviderError('DeepSeek response schema is invalid; reserve retained') from None

    def _parse_tool_response(self, data, allowed_tool_names=None):
        try:
            if not isinstance(data, dict) or not isinstance(data.get('choices'), list) or len(data['choices']) != 1:
                raise ValueError
            choice = data['choices'][0]
            if not isinstance(choice, dict) or set(choice) - {'message', 'finish_reason', 'index', 'logprobs'}:
                raise ValueError
            finish = choice.get('finish_reason')
            if finish not in ('stop', 'tool_calls'):
                raise ValueError
            message = choice.get('message')
            if (not isinstance(message, dict) or message.get('role') != 'assistant'
                    or set(message) - {'role', 'content', 'tool_calls', 'reasoning_content'}):
                raise ValueError
            content = message.get('content')
            if content is not None and not isinstance(content, str):
                raise ValueError
            canonical = {'role': 'assistant', 'content': content}
            if 'reasoning_content' in message:
                reasoning_content = message['reasoning_content']
                if reasoning_content is not None and not isinstance(reasoning_content, str):
                    raise ValueError
                if isinstance(reasoning_content, str):
                    canonical['reasoning_content'] = reasoning_content
            if finish == 'tool_calls':
                calls = message['tool_calls']
                self._validate_tool_calls(calls, allowed_tool_names)
                canonical['tool_calls'] = [
                    {'id': call['id'], 'type': 'function',
                     'function': {'name': call['function']['name'],
                                  'arguments': call['function']['arguments']}}
                    for call in calls]
            else:
                calls = message.get('tool_calls')
                if calls not in (None, []):
                    raise ValueError
            usage = self._extract_usage(data)
            if usage is None or usage['completion_tokens'] > self.max_tokens:
                raise ValueError
            served = data.get('model')
            if not isinstance(served, str) or not served:
                raise ValueError
            return canonical, usage, served, finish
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            raise ProviderError('DeepSeek response schema is invalid; reserve retained',
                                error_code='tool_response_schema_invalid') from None

    @staticmethod
    def _response_shape(data):
        """Return bounded structural metadata only; never copy response values."""
        def value_type(value):
            if value is None:
                return 'null'
            if isinstance(value, dict):
                return 'object'
            if isinstance(value, list):
                return 'array'
            if isinstance(value, bool):
                return 'boolean'
            if isinstance(value, str):
                return 'string'
            if isinstance(value, (int, float)):
                return 'number'
            return 'other'

        def known_types(value, keys):
            if not isinstance(value, dict):
                return {'value_type': value_type(value)}
            result = {key: value_type(value[key]) for key in keys if key in value}
            unknown_count = sum(1 for key in value if key not in keys)
            if unknown_count:
                result['unknown_field_count'] = unknown_count
            return result

        shape = {'top_level_type': value_type(data)}
        if not isinstance(data, dict):
            return shape
        shape['top_level_fields'] = known_types(data, {'choices', 'usage', 'model', 'id', 'object', 'created'})
        choices = data.get('choices')
        shape['choices_count'] = len(choices) if isinstance(choices, list) else None
        shape['choices_type'] = value_type(choices)
        shape['choices'] = []
        if isinstance(choices, list):
            for choice in choices[:4]:
                item = {'fields': known_types(choice, {'message', 'finish_reason', 'index', 'logprobs'})}
                if isinstance(choice, dict):
                    message = choice.get('message')
                    item['message'] = known_types(message, {'role', 'content', 'reasoning_content', 'tool_calls'})
                    calls = message.get('tool_calls') if isinstance(message, dict) else None
                    item['tool_calls_type'] = value_type(calls)
                    item['tool_calls_count'] = len(calls) if isinstance(calls, list) else None
                    item['tool_calls'] = []
                    if isinstance(calls, list):
                        for call in calls[:16]:
                            call_shape = {'fields': known_types(call, {'id', 'type', 'function', 'index'})}
                            function = call.get('function') if isinstance(call, dict) else None
                            call_shape['function'] = known_types(function, {'name', 'arguments'})
                            item['tool_calls'].append(call_shape)
                shape['choices'].append(item)
        return shape

    def _extract_usage(self, data):
        try:
            usage = data['usage']
            p, c = usage['prompt_tokens'], usage['completion_tokens']
            if type(p) is int and type(c) is int and p >= 0 and c >= 0:
                return {'prompt_tokens': p, 'completion_tokens': c}
        except (KeyError, TypeError):
            pass
        return None

    def _fee(self, usage):
        return (usage['prompt_tokens'] * self.input_price
                + usage['completion_tokens'] * self.output_price) / 1_000_000

    def usage_snapshot(self):
        with self._lock:
            snapshot = json.loads(json.dumps(self._ledger))
            snapshot['actual_usage_fee_estimate_cny'] = snapshot['usage_fee_estimate_cny']
            snapshot['conservative_fee_commitment_estimate_cny'] = (
                snapshot['reserved_fee_estimate_cny'] + snapshot['usage_fee_estimate_cny'])
            snapshot['fee_estimate_note'] = (
                'Usage-based fee estimate and conservative configured reservation; neither is an exact invoice guarantee.')
            return snapshot

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if hasattr(self, '_ledger'):
                self._ledger['closed'] = True
                self._save_ledger()
            if self._claim_fd is not None:
                os.close(self._claim_fd)
                self._claim_fd = None
            try:
                self._claim_path.unlink()
            except FileNotFoundError:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
