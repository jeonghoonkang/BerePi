"""Read measured output token counts without estimating from text length."""


def output_tokens(result):
    for data in (result, result.get('raw')):
        if not isinstance(data, dict):
            continue
        usage = data.get('usage')
        usage = usage if isinstance(usage, dict) else {}
        for value in (data.get('output_tokens'), usage.get('completion_tokens'),
                      usage.get('output_tokens'), data.get('eval_count')):
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                return value
    return None
