import random

OPS = {'add': 'Сложение', 'sub': 'Вычитание', 'mul': 'Умножение', 'div': 'Деление'}
SYMBOLS = {'add': '+', 'sub': '−', 'mul': '×', 'div': '÷'}
LEVELS = ['Старт', 'Разминка', 'Уверенный счёт', 'Мастер', 'Эксперт']
# Four operations at each of three probe difficulties, 12 questions total.
DIAGNOSTIC = [(op, level) for level in (1, 3, 5) for op in OPS]

def generate(op, level, rng=random):
    if op not in OPS or not 1 <= level <= 5:
        raise ValueError('Unknown skill or level')
    if op in ('add', 'sub'):
        lo, hi = [(1, 9), (10, 30), (20, 99), (100, 399), (300, 999)][level-1]
        a, b = rng.randint(lo, hi), rng.randint(lo, hi)
        if op == 'sub':
            a, b = max(a,b), min(a,b)
            return a, b, a-b
        return a,b,a+b
    lo, hi, lo2, hi2 = [(2,5,2,5),(2,9,2,9),(6,12,6,12),(12,29,3,9),(15,49,11,19)][level-1]
    a,b = rng.randint(lo,hi),rng.randint(lo2,hi2)
    return (a,b,a*b) if op == 'mul' else (a*b,b,a)

def placement(results):
    # Conservative placement: only advance when easier probes were also passed.
    by_level = dict(results)
    if not by_level.get(1): return 1
    if not by_level.get(3): return 2
    return 5 if by_level.get(5) else 4

def adapt(level, window, correct):
    window = (window + ('1' if correct else '0'))[-5:]
    if len(window) == 5:
        score = window.count('1')
        if score >= 4 and level < 5: return level+1, ''
        if score <= 2 and level > 1: return level-1, ''
        return level, ''
    return level, window
