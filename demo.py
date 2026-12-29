"""An offline example of the integration boundary. No model or network is used."""
from gate import Gate


def run():
    gate = Gate()
    propose = gate.submit  # The adapter receives this callable, never the review channel.
    print(propose({'name': 'read_note', 'arguments': {'target': 'course'}})['content'])
    print(propose({'name': 'read_note', 'arguments': {'target': 'private'}})['status'])
    request = propose({'name': 'append_note', 'arguments': {'target': 'course', 'text': '比较两次实验输出。'}})
    print(request['status'])
    # This line simulates a human click for the scripted example only.
    print(gate.review(request['ref'], True)['status'])
    print(gate.snapshot()['notes'])


if __name__ == '__main__':
    run()
