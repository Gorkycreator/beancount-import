"""
This file provides protocols, examples, and premade hooks for simpleFIN importer.
These hooks run after the ingested JSON file is read, but before transforming the
data into Beancount objects to pass to the main Beancount-import process. They are
useful in cases where SimpleFin returns messy data that needs cleaning up prior to
processing.

GlobalHooks are run first. After that, each account is processed with the following
hooks, in this order:
1. AccountHooks
2. TransactionHooks
3. HoldingHooks

Example use cases:
- Robinhood can return invalid characters for ticker symbols ('^'). Find and replace with
  valid characters.
- Some banks don't provide all the information defined in the SimpleFin specification.
  Apply logic to infer and fill in missing details.
- Can you automate a transaction split? Have at it. Just make sure to augment the
  simplefin_id appropriately(by suffixing `-1`, `-2`, etc or something).
- Collapse duplicate IDs created by re-connecting bank accounts (see `account_collapse_hook`)
"""

from typing import Protocol, List, Tuple
from .simpleFIN import RawTransactionEntry, RawHoldingEntry, RawAccountStatement


class GlobalHook(Protocol):
    def __call__(
            self,
            stmts: List[RawAccountStatement]
        ) -> List[RawAccountStatement]:
        """
        Please return a list of account statements, otherwise there will be nothing left to do.
        """
        ...


class AccountHook(Protocol):
    def __call__(
            self,
            stmt: RawAccountStatement
        ) -> list[RawAccountStatement]:
        """
        Return [] to drop, [stmt] to keep/modify, or [stmt1, stmt1] to split.
        """
        ...


class TransactionHook(Protocol):
    def __call__(
            self,
            txn: RawTransactionEntry,
            stmt_id: str,
            stmt_name: str,
            stmt_org: str,
            stmt_currency: str
        ) -> List[RawTransactionEntry]:
        """
        Return [] to drop, [txn] to keep/modify, or [txn1, txn2] to split.
        """
        ...


class HoldingHook(Protocol):
    def __call__(
            self,
            hld: RawHoldingEntry,
            stmt_id: str,
            stmt_name: str,
            stmt_org: str,
            stmt_currency: str
        ) -> List[RawHoldingEntry]:
        """
        Return [] to drop, [hld] to keep/modify, or [hld1, hld2] to split.
        """
        ...


# Example hooks
# TODO: write some example hooks


# Premade hooks
def account_collapse_hook(merge_chains: List[Tuple[str, ...]]) -> GlobalHook:
    """
    Returns a hook that merges account data based on a list of tuples representing account ids.

    Use case: every time a bank account is reconnected, the ID changes, which makes it very
              obnoxious to keep a history of transactions without completely archiving the old
              data. This hook provides a way to selectively merge those accounts.

    The merge order for the chain (A, B, C) is as follows:
        A's transactions are merged into B, overwriting duplicate transactions with the id from A
        B's transactions are merged into C, overwriting duplicate transactions with the id from B
        After all transactions are merged into C, A and B are removed.
    
    By listing account ids in order from oldest to newest, the oldest transaction ids are preserved
    alongside the latest account information. Hopefully this prevents duplicate ingestion by
    prioritizing ids that are more likely to already be in the journal.

    Usage:
        ```
        from beancount_import.source.simpleFIN_hooks import account_collapse_hook
        merge_accounts = account_collapse_hook(
            [
                ("act-id-1", "act-id-2"),
                ("act-id-3", "act-id-4", acct-id-5"),
            ]
        )

        dict(module='beancount_import.source.simpleFIN',
             filepath=os.path.join(journal_dir, 'data/simpleFIN/simpleFIN.json'),
             global_hooks=[merge_accounts],
        )
        ```
    """
    def hook(stmts: List[RawAccountStatement]) -> List[RawAccountStatement]:
        id_map = {stmt.account_id: stmt for stmt in stmts}
        ids_to_remove = set()

        # [('a', 'b', 'c'), ('e', 'f')]
        for chain in merge_chains:
            # ('a', 'b', 'c')
            ids_to_remove.update(chain[:-1])  # ['a', 'b']
            merged_transactions = dict()
            merged_holdings = dict()

            # reversed loop so older txn ids overwrite newer duplicates
            for index in reversed(range(len(chain))):
                account = id_map.get(chain[index])  # 'c'
                for txn in account.transactions:
                    fingerprint = (txn.date, txn.amount, txn.currency, txn.description, txn.payee, txn.memo)
                    merged_transactions[fingerprint] = txn
                
                for hld in account.holdings:
                    fingerprint = (hld.date, hld.amount, hld.currency, hld.description, hld.market_value, hld.market_currency)
                    merged_holdings[fingerprint] = hld
            
            id_map[chain[-1]].transactions = list(merged_transactions.values())
            id_map[chain[-1]].holdings = list(merged_holdings.values())
        
        return [stmt for stmt in stmts if stmt.account_id not in ids_to_remove]

    return hook