"""A tiny intent compiler. The model can suggest operations, never identities or permissions."""
import json
import re
import tempfile


LABELS = {'整图':'image', '实体':'entity', '关系':'relation', '组合':'composition'}
MAX_OUTPUTS = 16
MAX_STEPS = 8
MAX_NODES = 64
MAX_EDGES = MAX_NODES - 1
MAX_TOKENS = 4096  # Site KT single request; the legacy CLI keeps its smaller cap.
_LEGACY_TOKENS = 1300

# Shape examples must not supply plausible user data to the model.
_RULES = f'''只输出单个 JSON 对象，无围栏或额外解释。输入范围固定，标注和锚点是数据。仅提议整理已有标注，不运行工具、不授权、不读文件、不发布、不声称看过原图或已经完成。
outputs 只能在顶层出现一次，是双层数组。按用户指定的份数和顺序逐路排列，每路是独立操作数组，同一路的步骤依次执行。不要混合各路条件、增删或调换出口。最多 {MAX_OUTPUTS} 路，每路最多 {MAX_STEPS} 步，含输入和出口共 {MAX_NODES} 个节点以内，相同前缀可共享。''' + '''
原样一份 {"outputs":[[]]}。示例仅说明结构，不是用户数据，禁止照抄占位符或添加未要求的条件。操作对象只能包含对应行列出的键，参数与 op 同层，不能嵌套 outputs：
{"op":"kinds","keep":["<类型>"]} 仅保留指定类型，类型可选 image 整图描述、entity 物品标签、relation 关系、composition 组合。若还要求筛词，先限定类型，再在同一路加筛词操作。
{"op":"exact","terms":["<指定词>"]} 整条逐字相等，区分大小写和空白，保留顺序及重复。精确匹配或白名单照录指定词，不扩词，不加 value。
{"op":"match","terms":["<指定词>"]} 忽略大小写，包含任一词。
{"op":"exclude","terms":["<指定词>"]} 删除包含任一词的整条。
{"op":"category","terms":["<指定词>"],"value":"<品类名>"} 精确匹配实体，追加品类候选，不覆盖原文。仅此操作有 value。以上 terms 均为 1–20 个非空词，每词至多 60 字。
{"op":"glossary","map":{"<原词>":"<新词>"}} 字面改名，最多 30 对，各 1–40 字。
{"op":"limit","per_image":1} 每图限制条数，按要求填 1–200 的整数。
{"op":"linked","to":"<目标ID>"} 按指定出边目标 ID 过滤。
无法严格表达时只回 {"clarify":"一句必要的问题或限制"}，不可近似代替。'''

PROMPT = '你只提出标注整理方案，不执行任务。' + _RULES
CHAT_PROMPT = '''你是 JJRY 素材库的中文协作助手。以本轮请求为准，结合历史用户原话理解补充和短答。历史用户明确要求优先于助手猜测或转述；不得把讨论的反例当成要求。不让用户写规则或连线。回复三选一，不可混合：
1. 讨论、咨询或闲聊：{"answer":"自然、有内容的回答"}。
2. 目标不明或冲突：{"clarify":"唯一必要的问题","choices":["选项一","选项二"]}。
3. 整理请求：直接提私有方案，顶层可附 summary 用一句中文说明打算怎么做，不编造数量。缺证据由主机标待审，新视觉需另行授权。
''' + _RULES

_REVISION = '''
anchor.branches 是当前各路的步骤摘要，路和步骤均从 1 编号。修改方案必须带顶层 change，只交差异，不复述原步骤或兄弟路，主机会保留原参数。不确定哪一路时先问。
追加到一路的格式：{"change":{"mode":"append","output":1},"outputs":[[{"op":"limit","per_image":1}]]}。按用户要求填写路号和操作。从原素材替换整路用 replace。
替换该路某一步用 mode 为 step，在 change 里另加 step 步号。只删除该步用 outputs 为 [[]]。放宽条数要替换原限制而非追加。
新加一路用 {"mode":"add"} 作为 change，另给一路 outputs；若从某路复制后追加，在 change 内加 output 路号。
删除一路用 mode 为 remove，指定 output 路号，不带 outputs，至少保留一路。仅明确重做全部时用 {"mode":"reset"} 作为 change，另给完整 outputs。'''


def prompt_for(context, chat=True):
    """Only describe operations available at the current host-selected scope."""
    prompt = CHAT_PROMPT if chat else PROMPT
    context = context or {}
    if context.get('step'):
        if context['step']['type'] == 'sink':
            return prompt + '\n仅返回一条链，只包含要追加到选中出口前的操作。'
        return prompt + '\n仅返回替换选中步骤的一条链，跳过该步骤返回 {"outputs":[[]]}。'
    if chat and context.get('branches'):
        prompt += _REVISION
        if context.get('viewed_output'):
            prompt += '\nanchor.viewed_output 是当前查看的路号，仅用于理解“这路”“这一路”，不是编辑锁定；用户明确指定的路号始终优先。'
    return prompt


def sink_order(sink_id):
    """Numeric runs sort by value, with ID as tie-breaker (e.g. out02/out2)."""
    parts = re.split(r'([0-9]+)', sink_id)
    return tuple(int(s) if i % 2 else s for i, s in enumerate(parts)), sink_id


def _sinks(graph):
    return sorted((n['id'] for n in graph['nodes'] if n['type']=='sink'), key=sink_order)


def graph_location(graph, node_id):
    """Best-effort location for hub's parameter errors, before graph validation."""
    try:
        parent = {e['to']: e['from'] for e in graph['edges']}
        for index, sink in enumerate(_sinks(graph), 1):
            path = []
            while sink in parent and sink not in path:
                path.append(sink)
                sink = parent[sink]
            if node_id in path[1:]:
                return f'第{index}路第{len(path)-path.index(node_id)}步：'
    except (KeyError, TypeError, ValueError):
        pass
    return ''


def output_chains(graph):
    """Recover the existing single-parent chains in the UI's sorted sink order."""
    nodes={n['id']:n for n in graph['nodes']}
    parent={e['to']:e['from'] for e in graph['edges']}
    chains=[]
    for sink in _sinks(graph):
        chain=[]
        step=nodes[parent[sink]]
        while step['type']!='select':
            chain.append({'op':step['type'], **step['params']})
            step=nodes[parent[step['id']]]
        chains.append(chain[::-1])
    return chains


class PlannerError(ValueError):
    """Safe to reconstruct from just a code across the one-shot worker boundary."""
    messages = {
        'timeout': '规划等待超时，未执行。请缩短需求或稍后再试。',
        'upstream': '规划服务未正常返回，未执行。请稍后再试或检查服务连接。',
        'empty': '规划器没有返回正文，未执行。请简化需求后再试。',
        'format': '规划回复结构不明确，未执行。请说明想要的结果或要改哪一路。',
        'truncated': '规划回复过长或不完整，未执行。请分次补充各路要求。',
    }

    def __init__(self, code):
        self.code = code if isinstance(code, str) and code in self.messages else 'upstream'
        super().__init__(self.messages[self.code])


def _chains(outputs):
    # An explicit outputs value can omit one nesting level for a single chain.
    if isinstance(outputs, dict) and 'op' in outputs:
        outputs = [outputs]
    if isinstance(outputs, list) and outputs and all(isinstance(op, dict) and 'op' in op for op in outputs):
        return [outputs]
    if not isinstance(outputs, list) or not outputs or not all(isinstance(c, list) for c in outputs):
        raise PlannerError('format')
    return outputs


def _revision(spec, branches):
    """Copy only the changed path. Never reconstruct private operations from a summary."""
    change = spec.get('change')
    if not isinstance(change, dict) or not branches:
        raise ValueError('没有明确的修改目标。请指出第几路、新增一路，或说明要全部重做。')
    mode = change.get('mode')
    revised = list(branches)
    index = change.get('output')
    if mode == 'add' and set(change) == {'mode'}:
        source = []
    else:
        fields = {'mode', 'output', 'step'} if mode == 'step' else {'mode', 'output'}
        if set(change) != fields or type(index) is not int or not 1 <= index <= len(branches):
            raise ValueError(f'请选择现有的第1至第{len(branches)}路，并说明要改什么。')
        source = branches[index-1]
    if mode == 'remove':
        if 'outputs' in spec or len(branches) == 1:
            raise ValueError('删除整路时不能同时替换内容，且至少要保留一路。')
        del revised[index-1]
        return revised, min(index, len(revised))
    delta = _chains(spec.get('outputs'))
    if len(delta) != 1:
        raise ValueError('一次只能改动或新增一路，请分次补充。')
    chain = delta[0]
    if mode == 'add':
        revised.append(source + chain)
        return revised, len(revised)
    if mode == 'step':
        step = change['step']
        if type(step) is not int or not 1 <= step <= len(source):
            raise ValueError(f'第{index}路只有{len(source)}步，请确认要改哪一步。')
        revised[index-1] = source[:step-1] + chain + source[step:]
    elif mode == 'append' and chain:
        revised[index-1] = source + chain
    elif mode == 'replace':
        revised[index-1] = chain
    else:
        raise ValueError(f'第{index}路的修改方式不明确，请说明要增加、替换还是删除。')
    return revised, index


def _reset_requested(request):
    # A complete model plan isn't consent to replace an existing graph. Only a
    # clear current-turn instruction can authorize that scope, never history.
    return (not re.search(r'[?？]|(?:先别|不要|不必|不用|不能|是否|如果|只问|只回答)', request)
            and re.match(r'^(?:请|帮我|麻烦|现在|那就|把|将|\s)*(?:(?:全部|所有分支|所有路|整个方案|整图|整体|全图)(?:重新做|重做|重建|重新规划)|(?:重新做|重做|重建|重新规划)(?:全部|所有分支|所有路|整个方案|整图|全图)|从头重做|全新方案)', request))


def _delivery_count(request):
    """Only explicit output totals in this turn; never count items or infer from history."""
    text = re.sub(r'''“[^”]*”|「[^」]*」|‘[^’]*’|"[^"]*"|'[^']*'|`[^`]*`''', '…', request)
    if re.search(r'[?？]|不要|不必|不用|不分|(?:^|请|先|[，,。；;])别|如果|是否|或|(?:最多|至少|至多|不超过|大约)\s*[^，,。；;：:\n]*[路份]', text):
        return None
    number = r'\s*(\d{1,3}|十[一二三四五六七八九]?|[一二两三四五六七八九])\s*[路份]'
    totals = re.findall(r'(?:整理[成为]?|分别出|输出|(?<!区)分[成为]?|做成|交付)' + number +
                        r'(?=\s*(?:$|[，,。；;：:！!\n]|私有预览|预览|结果|给|吧))', text)
    totals += re.findall(r'把这' + number + r'\s*一起做成', text)
    if len(totals) != 1:
        return None
    value = totals[0].replace('两', '二')
    if value.isdecimal():
        return int(value) or None
    digits = '零一二三四五六七八九十'
    return 10 + digits.index(value[1]) if len(value) == 2 else digits.index(value)


def chat_response(spec, branches=(), request='', *, validate_plan=None):
    def plain(value, limit):
        if not isinstance(value, str) or not value.strip() or re.search(r'```|[{}]|<ui\b', value, re.I):
            raise PlannerError('format')
        return value.strip()[:limit]

    if not isinstance(spec, dict):
        raise PlannerError('format')
    if 'outputs' in spec or 'change' in spec:
        if set(spec) - {'outputs', 'summary', 'change'}:
            raise PlannerError('format')
        summary = plain(spec.get('summary', '已根据现有资料生成预览。'), 240)
        message = dict(kind='plan', message=summary, choices=[])
        if re.search(r'先别做|暂不执行|只回答|只讨论|先不做|不改图|不要建图', request):
            raise ValueError('本轮只需讨论，规划器却返回了操作方案。未创建预览，请重新提问。')
        if 'change' in spec and not (branches and spec['change'] == {'mode': 'reset'}):
            outputs, focus = _revision(spec, branches)
            message['focus_output'] = focus
        else:
            outputs = _chains(spec.get('outputs'))
            graph = compile_graph({'outputs': outputs}) if branches else None
            if branches and not _reset_requested(request):
                return dict(kind='clarify', message=f'当前的{len(branches)}路都保留了。请说明只改第几路、新增一路，还是全部重做？',
                            choices=['新增一路', '全部重做']), None
            expected = _delivery_count(request) if validate_plan is not None else None
            if expected and expected != len(outputs):
                # A count discrepancy must not turn an invalid proposal into a chat receipt.
                errors, _ = validate_plan(graph or compile_graph({'outputs': outputs}))
                if errors:
                    raise ValueError('规划结果未通过校验，未扣点。请检查步骤或缩小变更范围。')
                prompt = f'你要 {expected} 份，模型给出了 {len(outputs)} 份。未生成新预览，未扣点。'
                if expected > MAX_OUTPUTS:
                    return dict(kind='clarify', choices=[], message=prompt + f'每次最多 {MAX_OUTPUTS} 份，先做哪几份？'), None
                retry = ('全部重做，' if branches else '') + f'按前文要求输出 {expected} 份'
                return dict(kind='clarify', choices=[retry], message=prompt + '按前文要求再规划一次吗？'), None
        return message, {'outputs': outputs}
    key = 'clarify' if 'clarify' in spec else 'answer'
    choices = spec.get('choices', [])
    if set(spec) - {key, 'choices'} or not isinstance(choices, list):
        raise PlannerError('format')
    return dict(kind=key, message=plain(spec.get(key), 600), choices=[plain(c, 60) for c in choices[:3]]), None


def parse_local(text):
    """Deliberately narrow Chinese syntax; no partial execution on unknown intent."""
    outputs = []
    for branch in re.split(r'[；;\n]|另(?:一份|存一份)', text.strip().strip('。')):
        ops = []
        if not branch.strip(): continue
        for clause in re.split('[，,。]', branch):
            s = clause.strip()
            if not s: continue
            if s in ('原样', '原样输出', '全部描述') and not ops: continue
            if m := re.fullmatch(r'(?:只)?(?:保留|提取|输出)?((?:整图|实体|关系|组合)(?:[和与、及](?:整图|实体|关系|组合))*)', s):
                ops.append(dict(op='kinds',keep=[LABELS[x] for x in re.split('[和与、及]',m[1])]))
            elif m := re.fullmatch(r'(?:排除|过滤)(?:包含)?[「“]([^」”]+)[」”](?:的描述)?', s):
                ops.append(dict(op='exclude',terms=[m[1]]))
            elif m := re.fullmatch(r'[把将]?[「“]([^」”]+)[」”](?:换成|替换为|改成|改为)[「“]([^」”]+)[」”]', s):
                ops.append(dict(op='glossary',map={m[1]:m[2]}))
            elif m := re.fullmatch(r'每(?:张)?图(?:最多|保留|取|前)?\s*([0-9]{1,3})\s*条', s):
                ops.append(dict(op='limit',per_image=int(m[1])))
            elif m := re.fullmatch(r'(?:指向|关联到)[「“]([^」”]+)[」”]',s):
                ops.append(dict(op='linked',to=m[1]))
            else:
                raise ValueError('本地语法未识别「'+s[:48]+'」。不执行部分指令，请参考示例或使用 KT。')
        if not ops and branch.strip() not in ('原样','原样输出','全部描述'):
            raise ValueError('缺少明确的输出要求')
        outputs.append(ops)
    return {'outputs':outputs}


def interpret(text, step=None):
    """A small, explicit offline vocabulary; no LLM or arbitrary document access."""
    s = re.sub(r'^(?:麻烦|请|帮我|请帮我|把这一步|这一步|这步|这里|这几张|这些图|选中的|这两张|再|还是|改成只(?=保留))+[，, ]*', '', text.strip().rstrip('。！!'))
    if step and re.fullmatch(r'(?:先)?(?:跳过|删掉|删除|去掉|不用)(?:这一?步|这里|它)?', s):
        return {'outputs':[[]]}
    if step and step['type']=='glossary':
        m=re.fullmatch(r'(?:都|统一|全部)?(?:改叫|换成|改成|改为|叫|归为)[「“]?([^，；。！「」“”]{1,40})[」”]?',s)
        if m:
            return {'outputs':[[dict(op='glossary',map={k:m[1] for k in step['params']['map']})]]}
    if re.fullmatch(r'(?:只)?(?:留下|留|保留|要|提取)(?:图片的|每张的)?(?:物品|主体|物体|实体)(?:名称|标签|名词)?',s):
        return {'outputs':[[dict(op='kinds',keep=['entity'])]]}
    if re.fullmatch(r'(?:只)?(?:留下|留|保留|要|提取)(?:整图|原图|图片)(?:描述|说明)',s):
        return {'outputs':[[dict(op='kinds',keep=['image'])]]}
    m=re.fullmatch(r'(?:每张图?|每图)?(?:最多|只)?(?:留|保留|要|取)?(?:前)?\s*([一二两三四五六七八九十]|\d{1,3})\s*(?:条|个)(标签|描述|物品标签|实体)?',s)
    if m:
        v=m[1].replace('两','二'); count=int(v) if v.isdecimal() else '一二三四五六七八九十'.index(v)+1
        ops=[dict(op='kinds',keep=['entity'])] if m[2] in ('标签','物品标签','实体') else []
        return {'outputs':[ops+[dict(op='limit',per_image=count)]]}
    m=re.fullmatch(r'(?:把|将)?([^，,；;。\n]{1,65}?)(?:都|统一|都统一)?(?:换成|改名为|改成|改为|叫作|归为|改叫|合并为|合并成|统一为)([^，,；;。\n]{1,40})',s)
    if m:
        keys=[k.strip(' 「」“”') for k in re.split('[和与、]',m[1])]
        if any(k in ('这','它','都','统一','这批','标签','全部') for k in keys):
            raise ValueError('请说出原来的词，比如「把马克杯改成杯具」。')
        op=dict(op='glossary',map={k:m[2].strip(' 「」“”') for k in keys})
        return {'outputs':[[op]]}
    return parse_local(text)


def anchored_graph(spec, lines=None, base=None, node=None):
    """Bind input on the host, not in the model. Replace only the named operation.

    For an output anchor splice before that output. Shared parents and sibling
    branches are left intact; replacing a shared operation affects its children.
    """
    patch=compile_graph(spec)
    if base is None:
        if lines is not None: patch['nodes'][0]['params']={'lines':sorted(lines)}
        return patch
    if len(_sinks(patch)) != 1:raise ValueError('一次只能改这一步。想重新分支，请从素材库发起。')
    current=next((n for n in base['nodes'] if n['id']==node),None)
    if not current or current['type']=='select':raise ValueError('请选择要调整的步骤，或回到素材库重新选择。')
    sink=current['type']=='sink'
    if sink and len(patch['nodes']) == 2:raise ValueError('不能移除交付出口，请改动上游步骤。')
    used={n['id'] for n in base['nodes']}
    parent=next(e['from'] for e in base['edges'] if e['to']==node)
    nodes=[n for n in base['nodes'] if sink or n['id']!=node]
    edges=[e for e in base['edges'] if e['to']!=node and e['from']!=node]
    for i,part in enumerate(patch['nodes'][1:-1]):
        nid=node if not sink and not i else next('edit'+str(x) for x in range(MAX_NODES + MAX_STEPS) if 'edit'+str(x) not in used)
        used.add(nid); nodes.append({**part,'id':nid});edges.append({'from':parent,'to':nid});parent=nid
    children=[node] if sink else [e['to'] for e in base['edges'] if e['from']==node]
    edges.extend({'from':parent,'to':child} for child in children)
    graph = {'nodes':nodes,'edges':edges}
    _budget(graph)
    for index, chain in enumerate(output_chains(graph), 1):
        if len(chain) > MAX_STEPS:
            raise ValueError(f'调整后第{index}路超过 {MAX_STEPS} 步，请先精简已有步骤。')
    return graph


def _budget(graph):
    if len(graph['nodes']) > MAX_NODES or len(graph['edges']) > MAX_EDGES:
        raise ValueError(f'方案合计超过 {MAX_NODES} 个节点（含输入和各出口），请减少分支或合并步骤。')


def compile_graph(spec):
    if not isinstance(spec,dict) or set(spec)!={'outputs'}:
        if isinstance(spec,dict) and isinstance(spec.get('clarify'),str):raise ValueError('需澄清：'+spec['clarify'][:150])
        raise ValueError('需要明确的输出计划')
    branches = _chains(spec['outputs'])
    if len(branches) > MAX_OUTPUTS:
        raise ValueError(f'需要 {len(branches)} 路，但每个方案最多 {MAX_OUTPUTS} 路，请拆分整理。')
    nodes=[{'id':'input','type':'select'}];edges=[]; shared={}
    for i,branch in enumerate(branches,1):
        if len(branch) > MAX_STEPS:raise ValueError(f'第{i}路超过 {MAX_STEPS} 步，请精简该路。')
        parent='input'
        for position, op in enumerate(branch, 1):
            if not isinstance(op,dict) or op.get('op') not in ('kinds','exclude','glossary','limit','linked','match','exact','category'):
                raise ValueError(f'第{i}路第{position}步：此操作不在授权的标注整理范围内，请改用现有标注的筛选或整理。')
            key=(parent,json.dumps(op,ensure_ascii=False))
            if key not in shared:
                nid='n'+str(len(nodes));shared[key]=nid
                nodes.append({'id':nid,'type':op['op'],'params':{k:v for k,v in op.items() if k!='op'}})
                edges.append({'from':parent,'to':nid})
            parent=shared[key]
        sink=f'out{i}';nodes.append({'id':sink,'type':'sink'});edges.append({'from':parent,'to':sink})
    graph = dict(nodes=nodes,edges=edges)
    _budget(graph)
    return graph


def kt_card(graph):
    """KT host view: no untrusted node names, instructions, text or secrets in markup."""
    titles={'match':'子串包含','exact':'整条相等','category':'补充品类','select':'选中素材','kinds':'保留类型','linked':'关联筛选','exclude':'排除描述','glossary':'规范用词','limit':'限制条数'}
    ids={n['id']:f'n{i}' for i,n in enumerate(graph['nodes'])}
    lines=['<ui>','<card title="整理方案 · 草稿">','<diagram>','graph LR']
    sinks = _sinks(graph)
    count = len(sinks)
    for n in graph['nodes']:
        if n['type']=='sink':
            title='交付 '+chr(65+sinks.index(n['id']))
        else:title=titles[n['type']]
        lines.append(f'    {ids[n["id"]]}["{title}"]')
    lines.extend(f'    {ids[e["from"]]} --> {ids[e["to"]]}' for e in graph['edges'])
    lines.extend(['</diagram>',f'<text>共 {count} 份输出 · 未调用视觉模型 · 未发布</text>',
                  '<button send="请继续修改当前委托的方案，先问我哪些分支需要调整，不要发布。">调整方案</button>',
                  '</card>','</ui>'])
    return '\n'.join(lines)


def decode_reply(raw, chat=True):
    """Accept one complete reply, never scrape a plan from mixed prose or repair JSON."""
    if not isinstance(raw, str) or not raw.strip():
        raise PlannerError('empty')
    if len(raw) > 32768:
        raise PlannerError('truncated')
    raw = raw.strip().removeprefix('\ufeff').strip()
    fence = raw.startswith('```') and raw.endswith('```')
    if fence:
        raw = re.sub(r'^json', '', raw[3:-3].strip(), flags=re.I).strip()
    if not raw.startswith('{'):
        # A chatty model can answer without a wrapper, but JSON fragments, code,
        # protocol fields or tool/UI markup must not turn into successful answers.
        if (chat and not fence and re.search(r'[^\W\d_]', raw)
                and not re.search(r'''[{}\[\]<>]|```|^["']|\b(?:outputs?|op|change|answer|summary|clarify|choices|nodes|edges|tool_calls)\b["']?\s*[:=：]''', raw, re.I)
                and raw.casefold() not in ('true', 'false', 'null', 'nan', 'infinity')):
            return {'answer': raw}
        raise PlannerError('format')

    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise PlannerError('format')
        return data

    def invalid_number(_):
        # No operation, choice or branch number accepts floating point values.
        raise PlannerError('format')

    try:
        spec = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid_number, parse_float=invalid_number)
        json.dumps(spec, ensure_ascii=False).encode('utf8')  # reject unpaired surrogate escapes
    except (ValueError, RecursionError):
        raise PlannerError('format' if raw.endswith('}') else 'truncated') from None
    if 'outputs' in spec:
        spec['outputs'] = _chains(spec['outputs'])
    return spec


async def kt_spec(text, llm, context=None, dialogue=None):
    if hasattr(llm, 'jjry_plan'):
        # Site transport: a one-shot KT provider, not an agent/tool loop.
        raw = await llm.jjry_plan(text, context, dialogue)
        return decode_reply(raw, dialogue is not None)
    from kohakuterrarium import Agent
    from kohakuterrarium.core.config.types import AgentConfig
    prompt = prompt_for(context, chat=dialogue is not None)
    if dialogue is not None:
        text=json.dumps({'history':dialogue,'anchor':context,'request':text},ensure_ascii=False)
    elif context:
        text=json.dumps({'request':text,'anchor':context},ensure_ascii=False)
    cfg=AgentConfig(name='jjry-planner',system_prompt=prompt,ephemeral=True,fork_enabled=False,max_iterations=1,max_tokens=_LEGACY_TOKENS,temperature=0)
    with tempfile.TemporaryDirectory() as folder:
        agent=await Agent.build(cfg,llm=llm,pwd=folder,io='headless')
        for name in list(agent.tools):
            agent.registry.unregister_tool(name)
        async with agent:
            if agent.tools or agent.subagents:raise RuntimeError('expected empty tool set')
            try:
                result = await agent.run(text, timeout=35)
            except TimeoutError:
                raise PlannerError('timeout') from None
            if not result.ok or result.error or result.tool_calls:
                raise PlannerError('timeout' if result.status == 'timeout' else 'upstream')
            return decode_reply(result.text, dialogue is not None)
