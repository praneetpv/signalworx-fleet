# signalworx-fleet

Fleet leasing and management: maintenance authorisation. A pack for the [SignalWorx](https://github.com/praneetpv/SignalWorx) framework.
All data is made up.

## Use it

In the framework's virtual environment:

```bash
pip install -e ../signalworx-fleet
```

In `.env`, add `"fleet"` to `SIGNALWORX_TENANT_PACKS` and give an approver the role `fleet-approver`.
Restart, then try: `Review quote Q-1002`.

## Test it

```bash
pip install -r requirements-framework.txt
```

```bash
pip install -e ".[dev]"
```

```bash
pytest
```

The first command installs the tested framework version. Skip it if you already work on a local copy.
