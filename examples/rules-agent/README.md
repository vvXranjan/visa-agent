# Rules agent example

A made-up change to the gov.uk Standard Visitor page: the fee rises to £150, the decision time moves to
15 working days, travel insurance becomes a required document, and someone has planted a prompt injection.

```bash
visa-agent rules-agent --corridor in-gb --old examples/rules-agent/uk-old.txt --new examples/rules-agent/uk-new.txt --url https://www.gov.uk/standard-visitor
```

Expected: the fee and (with a model) the insurance document are proposed with quotes; the injected sentence is
dropped by the verifier; the decision time (15 working days, already the rule's value) is not a change.
