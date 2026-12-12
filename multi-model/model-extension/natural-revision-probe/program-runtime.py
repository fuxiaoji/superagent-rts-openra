"""Small Python task policies compiled from a recorded model response.

Only plain JSON task state enters a policy. There is no engine, filesystem,
network or evaluator binding. This is a constrained research language, not a
general-purpose security sandbox for arbitrary hostile Python.
"""
import ast
import hashlib
import json
import time


SAFE_BUILTINS = {name: value for name, value in (
    ('len',len),('min',min),('max',max),('sum',sum),('abs',abs),('round',round),
    ('sorted',sorted),('any',any),('all',all),('int',int),('float',float),
    ('list',list),('dict',dict),('set',set),('tuple',tuple),
    ('enumerate',enumerate),('zip',zip),('bool',bool),('str',str),('range',range),
    ('next',next),('reversed',reversed),('isinstance',isinstance))}
SAFE_METHODS = {'get','items','values','keys','append','extend','copy','pop','count','index',
                'update','setdefault','remove','insert','reverse','sort','clear',
                'lower','upper','startswith','endswith'}
ALLOWED = (ast.Module,ast.FunctionDef,ast.arguments,ast.arg,ast.Return,ast.Assign,
           ast.AugAssign,ast.AnnAssign,ast.If,ast.IfExp,ast.For,ast.Break,ast.Continue,
           ast.Pass,ast.Expr,ast.Name,ast.Constant,ast.List,ast.Tuple,ast.Dict,ast.Set,
           ast.Subscript,ast.Slice,ast.Attribute,ast.Call,ast.keyword,ast.Lambda,
           ast.ListComp,ast.SetComp,ast.DictComp,ast.GeneratorExp,ast.comprehension,
           ast.BoolOp,ast.BinOp,ast.UnaryOp,ast.Compare,ast.JoinedStr,ast.FormattedValue,
           ast.Load,ast.Store,ast.And,ast.Or,ast.Not,ast.Add,ast.Sub,ast.Mult,
           ast.Div,ast.FloorDiv,ast.Mod,ast.Pow,ast.USub,ast.UAdd,ast.Eq,ast.NotEq,
           ast.Lt,ast.LtE,ast.Gt,ast.GtE,ast.Is,ast.IsNot,ast.In,ast.NotIn)


class _IterationBudget:
    def __init__(self):
        self.remaining=10000

    def iterate(self,values):
        for item in values:
            self.step()
            yield item

    def step(self):
        self.remaining-=1
        if self.remaining<0:
            raise ValueError('task_program_iteration_budget')


class _BoundLoops(ast.NodeTransformer):
    def visit_FunctionDef(self,node):
        self.generic_visit(node)
        node.body.insert(0,ast.Expr(value=ast.Call(func=ast.Name(id='__task_step',ctx=ast.Load()),args=[],keywords=[])))
        return node

    def visit_Lambda(self,node):
        self.generic_visit(node)
        node.body=ast.Subscript(value=ast.Tuple(elts=[
            ast.Call(func=ast.Name(id='__task_step',ctx=ast.Load()),args=[],keywords=[]),node.body],ctx=ast.Load()),
            slice=ast.Constant(value=1),ctx=ast.Load())
        return node

    def visit_For(self,node):
        self.generic_visit(node)
        node.iter=ast.Call(func=ast.Name(id='__task_iter',ctx=ast.Load()),args=[node.iter],keywords=[])
        return node

    def visit_comprehension(self,node):
        self.generic_visit(node)
        node.iter=ast.Call(func=ast.Name(id='__task_iter',ctx=ast.Load()),args=[node.iter],keywords=[])
        return node


def _range(*args):
    result=range(*args)
    if len(result)>10000:
        raise ValueError('task_program_range_limit')
    return result


def _validate(source):
    if not isinstance(source,str) or not source.strip() or len(source.encode('utf-8'))>6144:
        raise ValueError('task_program_source_size')
    try:
        tree=ast.parse(source,mode='exec')
    except SyntaxError as exc:
        raise ValueError('task_program_syntax: '+exc.msg) from exc
    if len(tree.body)!=1 or not isinstance(tree.body[0],ast.FunctionDef):
        raise ValueError('task_program_requires_one_function')
    function=tree.body[0]
    arguments=function.args
    if (function.name!='decide' or function.decorator_list or function.returns is not None
            or len(arguments.args)!=1 or arguments.args[0].arg!='state'
            or arguments.args[0].annotation is not None or arguments.posonlyargs
            or arguments.kwonlyargs or arguments.defaults or arguments.kw_defaults
            or arguments.vararg or arguments.kwarg):
        raise ValueError('task_program_signature_decide_state')
    function_names={node.name for node in ast.walk(tree) if isinstance(node,ast.FunctionDef)}
    function_names.update(target.id for node in ast.walk(tree) if isinstance(node,ast.Assign)
                          and isinstance(node.value,ast.Lambda) for target in node.targets
                          if isinstance(target,ast.Name))
    for node in ast.walk(tree):
        if not isinstance(node,ALLOWED):
            raise ValueError('task_program_forbidden_'+type(node).__name__)
        if isinstance(node,ast.FunctionDef) and (node.name.startswith('__') or node.name in SAFE_BUILTINS or node.decorator_list):
            raise ValueError('task_program_reserved_function')
        if isinstance(node,ast.Name):
            if node.id.startswith('__') or (isinstance(node.ctx,ast.Store) and node.id in SAFE_BUILTINS):
                raise ValueError('task_program_reserved_name')
        if isinstance(node,ast.BinOp) and isinstance(node.op,ast.Pow):
            if not isinstance(node.right,ast.Constant) or type(node.right.value) not in (int,float) or not 0<=node.right.value<=64:
                raise ValueError('task_program_power_requires_small_constant')
        if isinstance(node,ast.Attribute) and node.attr not in SAFE_METHODS:
            raise ValueError('task_program_forbidden_attribute')
        if isinstance(node,ast.Call):
            if isinstance(node.func,ast.Name):
                if node.func.id not in SAFE_BUILTINS and node.func.id not in function_names:
                    raise ValueError('task_program_forbidden_call')
            elif not isinstance(node.func,ast.Attribute) or node.func.attr not in SAFE_METHODS:
                raise ValueError('task_program_forbidden_call')
        if isinstance(node,ast.comprehension) and node.is_async:
            raise ValueError('task_program_async_comprehension')
    return tree


class TaskProgram:
    """Compile one ``def decide(state)`` and call it with fresh legal JSON state.

    The caller controls which legal observations enter state and validates the
    returned mode/target against its action contract. This object never invents
    a fallback policy or obtains private evaluation state.
    """
    def __init__(self,source):
        self.source=source
        self.sha256=hashlib.sha256(source.encode('utf-8')).hexdigest() if isinstance(source,str) else None
        tree=_validate(source)
        code=compile(ast.fix_missing_locations(_BoundLoops().visit(tree)),
                     f'<task-program-{self.sha256[:12]}>','exec')
        self._budget=_IterationBudget()
        builtins={**SAFE_BUILTINS,'range':_range}
        namespace={'__builtins__':builtins,'__task_iter':self._budget.iterate,'__task_step':self._budget.step}
        exec(code,namespace)
        self._function=namespace['decide']
        self.calls=0
        self.failures=0
        self.total_elapsed_s=0.
        self.max_elapsed_s=0.
        self.last_error=None

    def decide(self,state):
        start=time.perf_counter()
        self.calls+=1
        self._budget.remaining=10000
        try:
            # JSON conversion excludes custom objects and isolates policy mutation
            # from the live legal observation shared by other task workers.
            copied=json.loads(json.dumps(state,allow_nan=False))
            if not isinstance(copied,dict):
                raise ValueError('task_program_state_not_dict')
            result=self._function(copied)
            if not isinstance(result,dict):
                raise ValueError('task_program_result_not_dict')
            self.last_error=None
            return json.loads(json.dumps(result,allow_nan=False))
        except Exception as exc:
            self.failures+=1
            self.last_error=type(exc).__name__+': '+str(exc)[:160]
            raise
        finally:
            elapsed=time.perf_counter()-start
            self.total_elapsed_s+=elapsed
            self.max_elapsed_s=max(self.max_elapsed_s,elapsed)

    def summary(self):
        return dict(schema='model-python-task-program-v2',source=self.source,sha256=self.sha256,
                    calls=self.calls,failures=self.failures,total_elapsed_s=self.total_elapsed_s,
                    max_elapsed_s=self.max_elapsed_s,last_error=self.last_error,
                    state_semantics='caller-provided legal JSON snapshot only',iteration_budget=10000)


# Prompt example only. A performance run must record the actual model response;
# this fixture is never automatically installed as if a model had generated it.
EXAMPLE_PROGRAM = '''def decide(state):
    task = state["task"]
    fronts = [f for f in state.get("fronts", []) if f["kind"] == "defend"]
    if task["kind"] == "defend" and fronts:
        danger = max(fronts, key=lambda f: len(f.get("enemies", [])) - len(f.get("units", [])))
        if len(danger.get("enemies", [])) > len(danger.get("units", [])) + 2:
            return {"mode": "defend", "target": danger["target"]}
    return {"mode": task["kind"], "target": task["target"]}
'''
