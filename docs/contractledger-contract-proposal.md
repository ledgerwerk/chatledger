# ContractLedger behavior contract proposal

## Target behavior

The approved initial behavior contract covers `ChatStore.integrity_diagnostics` in `chatledger/store.py`. Its public signature returns `list[str]`. The stable result-format guarantee is that findings are lexicographically sorted and duplicates are removed.

Accepted PEP 316 postcondition:

```python
post: __return__ == sorted(set(__return__))
```

This clause specifies only return ordering and deduplication. Characterization tests remain responsible for diagnostic content, filesystem safety, error handling, and non-mutation. No `Effects:` declaration is proposed, because ContractLedger effects are metadata and do not verify filesystem behavior.

## Current ContractLedger state

- Baseline mode: manual.
- Approved baseline: `.ledger/contractledger/baseline.json`, containing the one approved behavior contract.
- No effects declarations are present.
- `contractledger check . --json` reports no findings and a clean baseline.
- `contractledger baseline diff --json` reports `clean: true` after the integrity-diagnostics refactor.

## Approval boundary

The user approved the proposed contract before it was added. The user separately approved the initial baseline after reviewing the implemented contract and check results. Keep manual mode, and obtain user review and approval before accepting any future changed baseline.
