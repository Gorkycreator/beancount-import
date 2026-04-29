"""SimpleFIN transaction source.

Imports transactions, balance, and price information for accounts. This
source does not provide enough information about holdings to calculate
lots, so transactions are imported into an optional CASH account while
balance and price directives are added per stock.


Data format
===========

This importer uses the json paylod returned by SimpleFin's API. The data
should already be saved to a file on disk. Finance-dl has a corresponding
download script that calls the API and saves this file.

While beancount-import could technically include this behavior, it has been
separated because the API has a limited number of calls per day and that
should not be taxed by re-launching beancount-import.


Specifying the source to beancount_import
=========================================

Within your Python script for invoking beancount_import, use an expression
like the following to specify the SimpleFin source:

    dict(module='beancount_import.source.simpleFIN',
         filepath=os.path.join(journal_dir, 'data/simpleFIN/simpleFIN.json'),
    )

`journal_dir` is typically your root folder for beancount files, but so long as
the path resolves to a json file containing a dump of the API data, you can
generate the path however you prefer.


Specifying individual accounts
==============================

Mapping of SimpleFin accounts to Beancount accounts is specified in the
Beancount journal itself using metadata. You can associate them as follows:

    2014-01-01 open Assets:Investment:Vanguard:CASH
      simplefin_id: "ACT-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxx"
      check_regex_pattern: "Check #(\\d+)"

The `check_regex_pattern` key is optional, and should contain a valid regex
with exactly one capture group surrounding the check number. This regex will
be applied to the description of the transaction. If successful, the check
regex will add a `check: ####` metadata entry on the associated posting.
Non-numeric characters in the capture group will cause errors!

For accounts with holdings, they will be broken down into sub-accounts based
on the ticker symbol, which will optionally replace `:CASH` in the account name.

    2014-01-01 open Assets:Investment:Vanguard:CASH
      simplefin_id: "ACT-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxx"
    
    Assets:Investment:Vanguard:CASH  --> Cash transactions go here
    Assets:Investment:Vanguard:VOO   --> VOO balance directives go here

            -------- or ----------

    2014-01-01 open Assets:Investment:Vanguard
      simplefin_id: "ACT-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxx"
    
    Assets:Investment:Vanguard       --> Cash transactions go here
    Assets:Investment:Vanguard:VOO   --> VOO balance directives go here

If an unmapped SimpleFin account is identified in the source json, an error
will be thrown to the beancount-import errors tab. This includes the name of
the account alongside the id for quick reference.


Imported transaction format
===========================

    2012-07-27 * "a payee name" "transaction description - my memo"
      Assets:Savings:MyBank   115.83 USD
        date: 2012-07-27
        simplefin_trnid: "TRN-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxx"
        memo: "my memo"
        description: "transaction description"
        payee: "a payee name"
      Expenses:FIXME                -115.83 USD

The `simplefin_trnid` metadata field associates the posting with the corresponding
entry in the JSON file. The `memo`, `description`, and `payee` metadata fields
provide features for predicting the unknown `Expenses:FIXME` account.


Holding directives
==================

SimpleFIN can connect to brokerage accounts and retrieve transactions, but the
returned data just represents the cash side, and does not supply enough to
construct the lot that was purchased.

The user should set up the following:

2026-03-16 open Assets:MyBrokerage:CASH    USD
  simplefin_id: ######

Transactions will be suggested with one leg in this account, and the user can
put the other in a dummy account to fill in at a later date (or supply some
other source that matches the transaction).

Provided holdings are be treated as balances on the given dates. Testing proved
that, when cost basis was supplied, it was an average--which doesn't help much.
That info will be discarded and only the timestamp, ticker symbol, and shares
will be recorded in a balance and price directive.

For example, if SimpleFIN provides:
    {
        "id": "HOL-#########",
        "created": 1765913758,
        "currency": "USD",
        "cost_basis": "0.00",
        "description": "Some sort of stocky thing",
        "market_value": "507.68",
        "purchase_price": "0.00",
        "shares": "15.87",
        "symbol": "STOK"
    }

beancount-import will suggest:

2026-03-16 price STOK     31.98991808443604 USD
2026-03-16 balance Assets:MyBrokerage:STOK    15.87 STOK

Where...
- `created` is used to determine the date
- the connected account's "CASH" is replaced with the symbol
  - If the child account is not CASH, the symbol will just be added as a sub-account
- Market value and shares are used to calculate the price
- Currency is used to determine the price units



# TODO: this needs to be updated to represent the hook system
What to do when SimpleFin doesn't supply enough holding information
===================================================================

For certain accounts, SimpleFin can supply data with holes and/or information that
breaks Beancount's syntax. To handle these edge cases, you can supply a dictionary
to the parser via the `holding_metadata_fallback` argument. This dictionary should
follow the following format:

    {
        "<error regex>": <custom function>,
        ...
    }


======================================================

Author: Gorkycreator (https://github.com/Gorkycreator)
"""


import collections
import os
import json
from glob import glob
from collections import OrderedDict
import itertools
from typing import Callable, List, Optional, Any, Tuple, TYPE_CHECKING
from dataclasses import dataclass
from decimal import Decimal
import datetime
import re

from beancount.core.data import Balance, Transaction, Posting, Price, Directive, EMPTY_SET
from beancount.core.amount import Amount
from beancount.core.convert import get_weight
from beancount.core.flags import FLAG_OKAY
from beancount.core.number import ZERO
from beancount.ingest.importer import ImporterProtocol
from beancount.ingest.cache import get_file
from beancount.parser.booking_full import convert_costspec_to_cost
from beancount_import.training import ExampleKeyValuePairs

from ..matching import FIXME_ACCOUNT, CHECK_KEY, SimpleInventory
from . import Source, ImportResult, SourceResults
from ..journal_editor import JournalEditor
from .description_based_source import DescriptionBasedSource, get_pending_and_invalid_entries
from .mint import _get_key_from_posting
from ..posting_date import get_posting_date, POSTING_DATE_KEY

if TYPE_CHECKING:
    from simpleFIN_hooks import TransactionHook, HoldingHook, AccountHook, GlobalHook


# API dictionary keys
SIMPLEFIN_SRC_ACCOUNT_ID_KEY = 'id'
SIMPLEFIN_ACCOUNT_NAME_KEY = 'name'
SIMPLEFIN_ORG_KEY = 'org'
SIMPLEFIN_ORG_NAME_KEY = 'name'
SIMPLEFIN_CURRENCY_KEY = 'currency'
SIMPLEFIN_BALANCE_KEY = 'balance'
SIMPLEFIN_BALANCE_DATE_KEY = 'balance-date'

SIMPLEFIN_TRANSACTIONS_KEY = 'transactions'
SIMPLEFIN_TXN_ID_KEY = 'id'
SIMPLEFIN_TXN_DATE_KEY = 'transacted_at'
SIMPLEFIN_TXN_AMOUNT_KEY = 'amount'
SIMPLEFIN_TXN_DESC_KEY = 'description'
SIMPLEFIN_TXN_PAY_KEY = 'payee'
SIMPLEFIN_TXN_MEMO_KEY = 'memo'

SIMPLEFIN_HOLDINGS_KEY = 'holdings'
SIMPLEFIN_HLD_ID_KEY = 'id'
SIMPLEFIN_HLD_DATE_KEY = 'created'
SIMPLEFIN_HLD_CURRENCY_KEY = 'currency'
SIMPLEFIN_HLD_DESC_KEY = 'description'
SIMPLEFIN_HLD_MKT_VAL_KEY = 'market_value'
SIMPLEFIN_HLD_VALUE_KEY = 'shares'
SIMPLEFIN_HLD_TICKER_KEY = 'symbol'

# Beancount Metadata keys
SIMPLEFIN_ACCOUNT_ID_KEY = 'simplefin_id'
SIMPLEFIN_CHECK_REGEX_KEY = 'check_regex_pattern'
SIMPLEFIN_FITID_KEY = 'simplefin_trnid'
SIMPLEFIN_MEMO_KEY = 'memo'
POSTING_DESC_KEY = 'description'
POSTING_PAYEE_KEY = 'payee'


SIMPLEFIN_FEATURE_KEYS = [SIMPLEFIN_MEMO_KEY, POSTING_DESC_KEY, POSTING_PAYEE_KEY]

CASH_SUFFIX = ":CASH"
SECURITY_ROUNDING = 4


@dataclass
class RawEntry:
    id: str
    date: int
    amount: str
    currency: str
    description: str


@dataclass
class RawTransactionEntry(RawEntry):
    payee: str
    memo: str
    account: Optional[str] = None
    check_regex: Optional[str] = None


@dataclass
class RawHoldingEntry(RawEntry):
    market_value: float
    market_currency: str
    account: Optional[str] = None


@dataclass
class RawAccountStatement():
    account_id: str
    name: str
    org: str
    currency: str
    balance: dict[str: str]
    transactions: list[RawTransactionEntry]
    holdings:list[RawHoldingEntry]

    @classmethod
    def from_simplefin_statement(cls, data: dict[str: Any]) -> 'RawAccountStatement':
        id = data.get(SIMPLEFIN_SRC_ACCOUNT_ID_KEY)
        name = data.get(SIMPLEFIN_ACCOUNT_NAME_KEY)
        org = data.get(SIMPLEFIN_ORG_KEY)
        if org:
            org = org.get(SIMPLEFIN_ORG_NAME_KEY)
        else:
            org = "ERROR PARSING ORG"
        currency = data.get(SIMPLEFIN_CURRENCY_KEY)
        balance = {
            'date': data.get(SIMPLEFIN_BALANCE_DATE_KEY),
            'amount': data.get(SIMPLEFIN_BALANCE_KEY)
        }
        transaction_data = data.get(SIMPLEFIN_TRANSACTIONS_KEY)
        raw_transactions = list()

        for txn in transaction_data:
            raw_transactions.append(
                RawTransactionEntry(
                    id=txn.get(SIMPLEFIN_TXN_ID_KEY),
                    date=txn.get(SIMPLEFIN_TXN_DATE_KEY),
                    amount=txn.get(SIMPLEFIN_TXN_AMOUNT_KEY),
                    currency=currency,
                    description=txn.get(SIMPLEFIN_TXN_DESC_KEY),
                    payee=txn.get(SIMPLEFIN_TXN_PAY_KEY),
                    memo=txn.get(SIMPLEFIN_TXN_MEMO_KEY),
                )
            )

        holdings_data = data.get(SIMPLEFIN_HOLDINGS_KEY)
        raw_holdings = list()

        for hld in holdings_data:
            raw_holdings.append(
                RawHoldingEntry(
                    id=hld.get(SIMPLEFIN_HLD_ID_KEY),
                    date=hld.get(SIMPLEFIN_HLD_DATE_KEY),
                    amount=hld.get(SIMPLEFIN_HLD_VALUE_KEY),
                    currency=hld.get(SIMPLEFIN_HLD_TICKER_KEY),
                    description=hld.get(SIMPLEFIN_HLD_DESC_KEY),
                    market_value=hld.get(SIMPLEFIN_HLD_MKT_VAL_KEY),
                    market_currency=hld.get(SIMPLEFIN_HLD_CURRENCY_KEY),
                )
            )

        factory_cls = cls(
            account_id=id,
            name=name,
            org=org,
            currency=currency,
            balance=balance,
            transactions=raw_transactions,
            holdings=raw_holdings,
        )
        return factory_cls


class SimpleFinSource(Source):
    def __init__(self,
                 json_file: str,
                 global_hooks: List[GlobalHook] = list(),
                 account_hooks: List[AccountHook] = list(),
                 transaction_hooks: List[TransactionHook] = list(),
                 holding_hooks: List[HoldingHook] = list(),
                 **kwargs
        ) -> None:
        super().__init__(**kwargs)
        self.file = json_file
        self.log_status(f'SimpleFIN: loading {json_file}')
        with open(json_file, 'r') as f:
            simplefin_data = json.load(f)

        self.raw_statements = list()   # type: list[RawAccountStatement]

        for statement in simplefin_data.get('accounts'):
            self.raw_statements.append(RawAccountStatement.from_simplefin_statement(statement))

        self.global_hooks = global_hooks
        self.account_hooks = account_hooks
        self.transaction_hooks = transaction_hooks
        self.holding_hooks = holding_hooks
    
    def _process_hooks(self, raw_statements: List[RawAccountStatement]) -> List[RawAccountStatement]:
        # TODO: test and confirm this works with no hooks
        preprocessed_statements = raw_statements
        for hook in self.global_hooks:
            preprocessed_statements = hook(preprocessed_statements)

        final_output = list()
        for stmt in preprocessed_statements:
            statement_list = [stmt]
            for hook in self.account_hooks:
                resulting_statements = list()
                for s in statement_list:
                    hook_results = hook(s)
                    resulting_statements.extend(hook_results)
                statement_list = resulting_statements
            
            for current_statement in statement_list:
            
                processed_txns = list()
                for txn in current_statement.transactions:
                    txn_list = [txn]
                    for hook in self.transaction_hooks:
                        resulting_txns = list()
                        for t in txn_list:
                            hook_results = hook(
                                                t,
                                                current_statement.account_id,
                                                current_statement.name,
                                                current_statement.org,
                                                current_statement.currency
                                            )
                            resulting_txns.extend(hook_results)
                        txn_list = resulting_txns
                    processed_txns.extend(txn_list)
                
                current_statement.transactions = processed_txns

                processed_hlds = list()
                for hld in current_statement.holdings:
                    hld_list = [hld]
                    for hook in self.holding_hooks:
                        resulting_hlds = []
                        for h in hld_list:
                            hook_results = hook(
                                                h,
                                                current_statement.account_id,
                                                current_statement.name,
                                                current_statement.org,
                                                current_statement.currency
                                            )
                            resulting_hlds.extend(hook_results)
                        hld_list = resulting_hlds
                    processed_hlds.extend(hld_list)
                
                current_statement.holdings = processed_hlds

                final_output.append(current_statement)
        
        return final_output


    def prepare(self, journal: JournalEditor, results: SourceResults) -> None:
        """
        Take the JournalEditor, go through all the transactions, check against new entries.
        Add new entries to the SourceResults via `result.add_pending_entry`
        """
        adjusted_statements = self._process_hooks(self.raw_statements)

        state = PrepareState(self.file, adjusted_statements, journal, results)
        state.get_accounts_and_entries()

    def get_example_key_value_pairs(self, transaction: Transaction,
                                    posting: Posting) -> ExampleKeyValuePairs:
        result = dict()
        if posting.meta is None:
            return result
        meta = posting.meta
        for key in SIMPLEFIN_FEATURE_KEYS:
            value = meta.get(key)
            if value is not None:
                result[key] = value

        return result

    @property
    def name(self) -> str:
        return 'simpleFIN'


def build_transaction_entry(raw: RawTransactionEntry) -> Transaction:
    if raw.amount == ZERO:
        return None

    narration = ' - '.join(
        filter(None,
               (raw.description, raw.memo))
    ) 
    
    payee = '' if raw.description == raw.payee else raw.payee

    date = datetime.date.fromtimestamp(raw.date)

    entry = Transaction(
        meta=None,
        date=date,
        flag=FLAG_OKAY,
        payee=payee,
        narration=narration,
        tags=EMPTY_SET,
        links=EMPTY_SET,
        postings=list()
    )

    # Prep Metadata
    posting_meta = collections.OrderedDict()
    posting_meta[SIMPLEFIN_FITID_KEY] = raw.id
    posting_meta[POSTING_DATE_KEY] = date
    posting_meta[POSTING_DESC_KEY] = raw.description
    posting_meta[POSTING_PAYEE_KEY] = raw.payee

    if raw.memo:
        posting_meta[SIMPLEFIN_MEMO_KEY] = raw.memo
    
    check_number = scan_for_check_number_matches(raw.description, [raw.check_regex])

    if check_number:
        posting_meta[CHECK_KEY] = check_number

    # Generate postings
    amount = Decimal(raw.amount)
    entry.postings.append(
        Posting(
            account=raw.account,
            units=Amount(
                number=amount,
                currency=raw.currency,
            ),
            cost=None,
            price=None,
            flag=None,
            meta=posting_meta,
        )
    )

    entry.postings.append(
        Posting(
            account=FIXME_ACCOUNT,
            cost=None,
            price=None,
            flag=None,
            units=Amount(
                number=-amount,
                currency=raw.currency
            ),
            meta=None,
        )
    )

    return entry


def build_holding_entries(raw: RawHoldingEntry) -> tuple[str, Balance, Optional[Price]]:
    """
    Returns a string representing the account, a balance directive, and a price directive.
    Testing showed that some accounts can return holdings with no value, so skip the price
    directive on those.
    """

    date = datetime.date.fromtimestamp(raw.date)

    account = raw.account
    suffix = f":{raw.currency}"
    if CASH_SUFFIX in account:
        account = account.replace(CASH_SUFFIX, suffix)
    else:
        account = f"{account}{suffix}"

    balance = build_balance_entry(date, account, raw.amount, raw.currency)

    price = None
    if float(raw.amount):
        market_price = float(raw.market_value) / float(raw.amount)
        market_price = str(round(market_price, SECURITY_ROUNDING))
        price = build_price_entry(date, raw.currency, market_price, raw.market_currency)

    return account, balance, price


def build_balance_entry(date: datetime.date, account: str, amount: str, currency: str) -> Balance:
    balance = Balance(
        meta={},
        date=date,
        account=account,
        amount=Amount(
            number=Decimal(amount),
            currency=currency,
        ),
        tolerance=None,
        diff_amount=None,
    )
    return balance


def build_price_entry(
        date: datetime.date,
        security: str,
        market_value: str,
        market_currency: str
    ) -> Price:
    price = Price(
        date=date,
        meta=None,
        currency=security,
        amount=Amount(
            number=Decimal(market_value),
            currency=market_currency,
        ),
    )
    return price


def scan_for_check_number_matches(desc: str, check_regexs: list[str]) -> Optional[Decimal]:
  for regex in check_regexs:
        if regex == None:
          continue
        match = re.search(regex, desc)
        if match:
            return Decimal(match.group(1))
  return None


def get_account_map(accounts) -> Tuple[dict, dict, dict]:
    """
    Provides mapping to look up...
     - simplefin ids from the account name
     - account names from simplefin ids
     - check regexes from account names
    """
    account_to_simplefin_id = dict()
    simplefin_id_to_account = dict()
    account_to_check_regex = dict()
    for entry in accounts.values():
        meta = entry.meta
        if meta is None:
            continue
        simplefin_id = entry.meta.get(SIMPLEFIN_ACCOUNT_ID_KEY)
        if simplefin_id is None:
            continue
        check_regex = entry.meta.get(SIMPLEFIN_CHECK_REGEX_KEY, None)
        account_to_simplefin_id[entry.account] = simplefin_id
        simplefin_id_to_account[simplefin_id] = entry.account
        account_to_check_regex[entry.account] = check_regex
    return account_to_simplefin_id, simplefin_id_to_account, account_to_check_regex


class PrepareState(object):
    def __init__(
            self,
            source_file: str,
            raw_statements: list[RawAccountStatement],
            journal: JournalEditor,
            results: SourceResults
        ) -> None:
        """
        PrepareState takes the raw statements and the beancount journal to generate a list
        of pending entries that haven't yet been ingested and add them to the results to be
        mixed/deduplicated with other data sources.
        """

        self.source_file = source_file
        self.raw_statements = raw_statements
        self.journal = journal
        acct_to_sid, sid_to_acct, acct_to_check = get_account_map(
            journal.accounts)
        
        self.account_to_simplefin_id = acct_to_sid
        self.simplefin_id_to_account = sid_to_acct
        self.check_regex_registry = acct_to_check

        results.add_accounts(self.account_to_simplefin_id.keys())

        self.results = results
        self.matched_transaction_ids = set()

        self._process_journal_entries()

    def _process_journal_entries(self):
        for entry in self.journal.all_entries:
            if isinstance(entry, Transaction):
                last_lineno = None
                for posting in entry.postings:
                    meta = posting.meta
                    if meta is None:
                        continue
                    new_lineno = meta['lineno']
                    if new_lineno is not None and new_lineno == last_lineno:
                        continue
                    last_lineno = new_lineno
                    txn_id = meta.get(SIMPLEFIN_FITID_KEY, None)
                    if txn_id is None:
                        continue
                    
                    self.results.add_account(posting.account)

                    self.matched_transaction_ids.add(txn_id)

    def get_accounts_and_entries(self):
        for raw in self.raw_statements:
            self._process_raw_account(raw)
    
    def _process_raw_account(self, raw_acct: RawAccountStatement):
        account = self.simplefin_id_to_account.get(raw_acct.account_id)
        if account is None:
            all = [(self.simplefin_id_to_account.get(key), key) for key in self.simplefin_id_to_account.keys()]
            acct_name = raw_acct.name
            org = raw_acct.org
            msg = (f'No account matching Simplefin ID: {raw_acct.account_id} '
                   f'Name of account: {acct_name} from {org}.')
            msg += "\n\nAdd this ID to the metadata on an open directive, like so: `simplefin_id: \"<id>\"`"
            msg += f"\nKnown accounts: {all}"
            self.results.add_warning(msg)
            return

        bal_date = datetime.date.fromtimestamp(raw_acct.balance.get('date'))
        bal_amnt = raw_acct.balance.get('amount')
        balance = build_balance_entry(bal_date, account, bal_amnt, raw_acct.currency)
        self.results.add_pending_entry(ImportResult(
            date=bal_date, entries=[balance], info=get_info(self.source_file)
        ))

        pending_transactions = list()
        for raw_txn in raw_acct.transactions:
            if raw_txn.id in self.matched_transaction_ids:
                continue
            
            # added here because the initial parsing lacks beancount journal info
            raw_txn.account = account
            raw_txn.check_regex = self.check_regex_registry.get(account)

            txn = build_transaction_entry(raw_txn)
            
            if txn:
                pending_transactions.append(ImportResult(
                date=txn.date, entries=[txn], info=get_info(self.source_file)
            ))
        
        for raw_hld in raw_acct.holdings:
            if raw_hld.id in self.matched_transaction_ids:
                continue

            # added here because the initial parsing lacks beancount journal info
            raw_hld.account = account

            new_account, balance, price = build_holding_entries(raw_hld)

            directives = [balance]
            if price:
                directives.append(price)

            self.results.add_account(new_account)
            pending_transactions.append(ImportResult(
                date=raw_hld.date, entries=directives, info=get_info(self.source_file)
            ))
        
        self.results.add_pending_entries(pending_transactions)
        

def get_info(file):
    return dict(type="application/simplefin", filename=file)


def load(spec, log_status):
    return SimpleFinSource(log_status=log_status, **spec)
