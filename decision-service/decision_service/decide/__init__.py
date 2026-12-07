"""The decision step: gate, document, one model call, fixed rules, one recorded decision per event.

Needs the 'decide' extras (LangGraph, Pydantic, Anthropic's SDK):
    py -m pip install langgraph pydantic anthropic
The rest of the package (the poller and its reports) works without them.
"""
