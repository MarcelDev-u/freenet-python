"""Use independent codecs for contract fields and their updates."""

from freenet.guest import (Deser, InvalidDelta, Requirements, _check_key,
                           pack, unpack)


class Codec:
    """Adapt an encoder and decoder for use on the client and in WASM."""

    def __init__(self, encode, decode):
        self.encode = encode
        self.decode = decode


def _identity(data):
    return data


RAW = Codec(_identity, _identity)


class Change:
    """Keep the difference between absent data and a decoded empty value."""

    def __init__(self, key, state, delta, state_codec, delta_codec):
        self.related_to = key
        self.has_state = state is not None
        self.has_delta = delta is not None
        self.state = state_codec.decode(state) if self.has_state else None
        self.delta = delta_codec.decode(delta) if self.has_delta else None

    def project(self, state, delta):
        """Map present values and keep the original presence flags."""
        change = Change(self.related_to, None, None, RAW, RAW)
        if self.has_state:
            change.state = state(self.state)
            change.has_state = True
        if self.has_delta:
            change.delta = delta(self.delta)
            change.has_delta = True
        return change


def _first(values):
    if not values:
        raise ValueError("A vector update needs at least one state")
    return values[0]


class Vector:
    """Apply one component to each value and combine the results."""

    def __init__(self, component, initial, merge_summary, merge_delta):
        self.component = component
        self.initial = initial
        self.merge_summary = merge_summary
        self.merge_delta = merge_delta

    def validate(self, values, ctx):
        for value in values:
            result = self.component.validate(value, ctx)
            if result is not True:
                return result
        return True

    def merge(self, values, changes, ctx):
        if not values:
            return []
        # The Rust vector adapter broadcasts the first local state.
        local = []
        for change in changes:
            if change.related_to is None:
                change = change.project(_first, _identity)
            local.append(change)
        projected = tuple(local)
        result = []
        for value in values:
            updated = self.component.merge(value, projected, ctx)
            if isinstance(updated, Requirements):
                return updated
            result.append(updated)
        return result

    def summarize(self, values, ctx):
        summary = self.initial()
        for value in values:
            child = self.component.summarize(value, ctx)
            summary = self.merge_summary(summary, child)
        return summary

    def delta(self, values, known, ctx):
        if not values:
            raise InvalidDelta()
        result = self.component.delta(values[0], known, ctx)
        for i in range(1, len(values)):
            child = self.component.delta(values[i], known, ctx)
            result = self.merge_delta(result, child)
        return result


class Context:
    """Supply the original record and decoded parameters to each field."""

    def __init__(self, record, parameters, related=None):
        self.related = {} if related is None else related
        self.pending = {}
        self.not_found = {}
        self.record = record
        self.parameters = parameters

    def status(self, key):
        """Check the related state before you request it."""
        if key in self.related:
            return "found"
        if key in self.pending:
            return "pending"
        if key in self.not_found:
            return "not_found"
        return "not_requested"


class Field:
    """Pair a component with its state, summary and delta formats."""

    def __init__(self, component, state=None, summary=None, delta=None):
        self.component = component
        state = RAW if state is None else state
        self.state = state
        self.summary = state if summary is None else summary
        self.delta = state if delta is None else delta

    def as_contract(self, instance_id, parameters=None):
        """Use this component as a root without a record header."""
        hooks = _Root(self.component, instance_id)
        return TypedContract(hooks, self.state, parameters,
                             self.summary, self.delta)


class _Root:
    def __init__(self, component, instance_id):
        self.component = component
        self.instance_id = instance_id

    def _context(self, value, params, related):
        ctx = Context({"state": value}, params, related._states)
        ctx.not_found = related._missing
        ctx.pending = related._pending
        return ctx

    def verify(self, value, params, related):
        ctx = self._context(value, params, related)
        return self.component.validate(value, ctx)

    def merge(self, value, params, change, related):
        ctx = self._context(value, params, related)
        return self.component.merge(value, (change,), ctx)

    def summarize(self, value, params):
        ctx = Context({"state": value}, params)
        return self.component.summarize(value, ctx)

    def delta(self, value, params, known):
        ctx = Context({"state": value}, params)
        return self.component.delta(value, known, ctx)


class _Record:
    def __init__(self, fields, kind):
        self.codecs = {}
        for name, field in fields.items():
            self.codecs[name] = getattr(field, kind)

    def encode(self, record):
        if len(record) != len(self.codecs):
            raise ValueError("Check the record fields")
        return pack(*[c.encode(record[k]) for k, c in self.codecs.items()])

    def decode(self, data):
        values = unpack(data, len(self.codecs))
        result = {}
        for i, name in enumerate(self.codecs):
            result[name] = self.codecs[name].decode(values[i])
        return result


class Contract:
    """Compose components in field order. Keep the order across versions."""

    def __init__(self, fields, parameters=None, related=None,
                 strict_related=False):
        self.strict_related = strict_related
        if not fields:
            raise ValueError("Supply at least one field")
        self.fields = fields.copy()
        self.parameters = RAW if parameters is None else parameters
        self.related = {} if related is None else related.copy()
        self.state = _Record(self.fields, "state")
        self.summary = _Record(self.fields, "summary")
        self.delta = _Record(self.fields, "delta")

    def _context(self, state, parameters):
        if parameters is None:
            parameters = b""
        return Context(self.state.decode(state),
                       self.parameters.decode(parameters))

    def validate(self, state, parameters=None, related=None):
        """Check all fields and combine missing contract IDs for one retry."""
        try:
            ctx = self._context(state, parameters)
            if related is not None:
                for key, data in related.items():
                    _check_key(key)
                    if data is None:
                        ctx.not_found[key] = True
                        continue
                    if not isinstance(data, bytes):
                        return False
                    codec = self.related.get(key, (RAW, RAW))[0]
                    ctx.related[key] = codec.decode(data)
            missing = {}
            for name, field in self.fields.items():
                result = field.component.validate(ctx.record[name], ctx)
                if isinstance(result, Requirements):
                    for key, subscribe in result.requests:
                        if subscribe or key in ctx.related:
                            return False
                        missing[key] = False
                        ctx.pending[key] = True
                elif result is not True:
                    return False
            if missing:
                return Requirements(list(missing.items()))
            return True
        except ValueError:
            return False

    def _changes(self, updates, ctx):
        changes = {name: [] for name in self.fields}
        for item in updates:
            key = item.related_to
            if key is not None:
                if self.strict_related and key not in self.related:
                    raise ValueError("Unknown related contract")
                state, delta = self.related.get(key, (RAW, RAW))
                related = Change(key, item.state, item.delta, state, delta)
                if related.has_state:
                    ctx.related[key] = related.state
                for name in changes:
                    changes[name].append(related)
                continue
            states = self._split(item.state)
            deltas = self._split(item.delta, True)
            for i, name in enumerate(self.fields):
                field = self.fields[name]
                changes[name].append(Change(None, states[i], deltas[i],
                                            field.state, field.delta))
        return changes

    def _split(self, data, delta=False):
        if data is None or (delta and data == b""):
            return [data] * len(self.fields)
        return unpack(data, len(self.fields))

    def update_batch(self, state, updates, parameters=None):
        ctx = self._context(state, parameters)
        changes = self._changes(updates, ctx)
        requests = {}
        result = {}
        for name, field in self.fields.items():
            value = field.component.merge(ctx.record[name],
                                          tuple(changes[name]), ctx)
            if isinstance(value, Requirements):
                # Core can retry the batch only once. Ask for all keys now.
                for key, subscribe in value.requests:
                    ctx.pending[key] = True
                    requests[key] = subscribe or requests.get(key, False)
            else:
                result[name] = value
        if requests:
            return Requirements(list(requests.items()))
        return self.state.encode(result)

    def summarize(self, state, parameters=None):
        ctx = self._context(state, parameters)
        values = {}
        for name, field in self.fields.items():
            values[name] = field.component.summarize(ctx.record[name], ctx)
        return self.summary.encode(values)

    def get_delta(self, state, summary, parameters=None):
        ctx = self._context(state, parameters)
        known = self.summary.decode(summary) if summary else {}
        values = {}
        for name, field in self.fields.items():
            values[name] = field.component.delta(ctx.record[name],
                                                 known.get(name), ctx)
        return self.delta.encode(values)


class RelatedStates:
    """Decode only the related states that the contract reads."""

    def __init__(self, states=None):
        self._states = {}
        self._missing = {}
        self._pending = {}
        if states is not None:
            for key, data in states.items():
                _check_key(key)
                if data is None:
                    self._missing[key] = True
                elif isinstance(data, bytes):
                    self._states[key] = data
                else:
                    raise TypeError("Supply bytes or None for a related state")

    def get(self, contract, parameters):
        key = contract.instance_id(parameters)
        if key in self._states:
            return "found", contract.state.decode(self._states[key])
        if key in self._pending:
            return "pending", None
        if key in self._missing:
            return "not_found", None
        return "not_requested", None

    def request(self, key):
        _check_key(key)
        self._pending[key] = False

    def merge(self, other):
        self._states.update(other._states)
        self._pending.update(other._pending)
        self._missing.update(other._missing)

    def requirements(self):
        return Requirements(list(self._pending.items()))


def _convert(method, *args):
    try:
        return method(*args)
    except ValueError as error:
        raise Deser(str(error))
    except TypeError as error:
        raise Deser(str(error))


class TypedContract:
    """Use one state codec without the field headers of Contract."""

    def __init__(self, hooks, state, parameters=None, summary=None,
                 delta=None):
        self.hooks = hooks
        self.state = state
        self.parameters = RAW if parameters is None else parameters
        self.summary = state if summary is None else summary
        self.delta = state if delta is None else delta

    def _params(self, data):
        return _convert(self.parameters.decode, b"" if data is None else data)

    def instance_id(self, parameters):
        key = self.hooks.instance_id(parameters)
        _check_key(key)
        return key

    def validate(self, state, parameters=None, related=None):
        params = self._params(parameters)
        value = _convert(self.state.decode, state)
        return self.hooks.verify(value, params, RelatedStates(related))

    def update_batch(self, state, updates, parameters=None):
        params = self._params(parameters)
        value = _convert(self.state.decode, state)
        related = RelatedStates()
        local = []
        # Every merge sees the last related state in the complete batch.
        for item in updates:
            if item.related_to is None:
                local.append(item)
            elif item.state is not None:
                related._states[item.related_to] = item.state
        for item in local:
            change = _convert(Change, None, item.state, item.delta,
                              self.state, self.delta)
            value = self.hooks.merge(value, params, change, related)
            if isinstance(value, Requirements):
                return value
        return _convert(self.state.encode, value)

    def summarize(self, state, parameters=None):
        params = self._params(parameters)
        return _convert(self.summary.encode, self.hooks.summarize(
            _convert(self.state.decode, state), params))

    def get_delta(self, state, summary, parameters=None):
        params = self._params(parameters)
        value = _convert(self.state.decode, state)
        known = _convert(self.summary.decode, summary)
        return _convert(self.delta.encode, self.hooks.delta(value, params,
                                                            known))
