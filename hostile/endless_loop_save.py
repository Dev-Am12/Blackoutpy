"""expect: exit=2
message: ran longer than
args: --old '{"a": 1}' --new '{"a": 2}' --timeout 0.05
"""


def save(path, value):
    while True:
        pass


def load(path):
    return None
