"""SimpleFIN transaction source.

It imports transactions, balance information, and price information.

Data format
===========

To use, first download transaction data into a directory on the filesystem.  You
might have a directory structure like:

    financial/
      data/
        institution/
          account_id/
            *.ofx

where financial/ also contains your beancount journal files, and `institution`
and `account_id` are replaced by the actual institution and account id.

If your institution supports the OFX protocol, you can use the finance_dl.ofx
module to automatically download data in the requisite format.  You can also
manually download OFX-format statements and place them in a directory.
Duplicate transactions, as determined by the FITID field, are automatically
excluded.  Therefore, if downloading manually, you should just ensure that there
are no gaps in the date ranges selected; overlap will not cause any problems.

Specifying the source to beancount_import
=========================================

Within your Python script for invoking beancount_import, you might use an
expression like the following to specify the ofx source:

    dict(module='beancount_import.source.simpleFIN',
         filepath=os.path.join(journal_dir, 'data/simpleFIN/simpleFIN.json'),
    )

where `journal_dir` refers to the financial/ directory.

The `cache_filename` key is optional, but is recommended to speed up parsing if
you have a large amount of OFX data.  When using the `cache_filename` option,
adding and deleting OFX files is fine, but if you modify existing OFX files, you
must delete the cahe file manually.

Specifying individual accounts
==============================

The source specification does not itself indicate anything about the mapping to
accounts.  That information is instead specified in the Beancount journal
itself.

SimpleFIN maintains an ID per account that can be used to uinquely identify
a mapping to the appropriate beancount account.  You can associate a given
SimpleFIN account ID with a Beancount account as follows:

    2014-01-01 open Assets:Investment:Vanguard
      simplefin_id: "ACT-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxx"
      simplefin_account_type: "securities_only"

The `simplefin_id` and `ofx_account_type` metadata fields must be specified.


The `ofx_account_type` must be one of the following:

  - `"cash_only"`: Indicates that the account holds cash only, no securities.
    Transactions are posted directly to the specified Beancount account, rather
    than to a `:Cash` suffix.  Any transactions involving securities found in
    the OFX file will be assumed to due to a bank deposit sweep program, or
    similar, and are ignored.

 - `"securities_and_cash"`: Indicates that the account holds both securities and
   cash.  All BUY* transactions are funded from a `:Cash`-suffixed account, and
   the proceeds of all SELL* and INCOME transactions are also posted to the
   `:Cash`-suffixed account.

 - `"securities_only"`: Indicates that the account holds securities, and no cash
   (e.g. many types of Vanguard accounts).  All BUY* transactions are funded
   from an unknown, external account (which may be predicted automatically), and
   the proceeds of all SELL* and INCOME transactions are also posted to an
   unknown, external account.

 - `"securities_and_pending_cash"`: Like the `"securities_only"` case, indicates
   that the account holds securities, and no cash.  However, a fictitious
   `:Cash`-suffixed account is still used to fund all BUY* transactions and for
   the proceeds from all SELL* and INCOME transactions (like the
   `"securities_and_cash"` case).  Additionally, for each such transaction, a
   separate transfer transaction between the `:Cash`-suffixed account and an
   unknown external account is also created, in order to restore the balance of
   the `:Cash` account to zero.  In most cases the `"securities_only"` account
   type will be preferable to this account type, but this account type may make
   it easier to manually enter transactions, may be more compatible with
   existing transactions not imported using this module, and may also help avoid
   balance discrepancies in the case that two institutions post a transaction on
   different dates.

Depending on the type of the account and the type of transactions to be
imported, some additional metadata fields must also be specified for the
account.

For all types of accounts, the following optional metadata fields may be
specified:

 - `quantity_round_digits`: Rounds the number of units to this many decimal
   places.  This can be useful for avoiding balance errors in some cases.  For
   example, Vanguard 401k accounts may benefit from a `quantity_round_digits`
   value of 3.

 - `ignore_transaction_regexp`: Specifies a regular expression (in the syntax
   accepted by the Python `re` module) to be matched against the start of the
   narration of each generated transaction.  Transactions that match are
   skipped.  This is useful for dealing with spurious transactions of a
   particular form.

For accounts with non-cash holdings, the following metadata fields may be
specified:

 - `xxx_income_account`, where `xxx` is one of `div`, `interest`, `cgshort`,
   `cglong`, or `misc`: Specifies the income account prefix used for
   transactions with an `INCOMETYPE` of `DIV`, `INTEREST`, `CGSHORT`, `CGLONG`,
   or `MISC`, respectively.  If you specify a `div_income_account` of
   `"Income:MyBank:Dividends"`, and then receive a dividend from a security
   `XYZ`, the income will be posted to `Income:MyBank:Dividends:XYZ`.

 - `capital_gains_account`: Specifies the account prefix used for capital gains
   and losses due to the sale of any security.  If you specify a
   `capital_gains_account` of `"Income:MyBank:Capital-Gains"` and then sell
   shares of a security `XYZ`, the gains or losses will be posted to
   `Income:MyBank:Capital-Gains:XYZ`.

 - `fees_account`: Brokerage fees associated with individual transactions are
   posted to this account.  A typical value would be
   `"Expenses:Investment-Fees:MyBank:Brokerage-Fees"`.

 - `commission_account`: Commission fees associated with individual transactions
   are posted to this account.  A typical value would be
   `"Expenses:Investment-Fees:MyBank:Commission-Fees"`.

Each of the above fields is required if, and only if, an imported transaction
requires it.  For example, you need not specify a `div_income_account` if you
have no dividend transactions.

For 401(k) accounts, several additional metadata fields may also be specified:

 - `xxx_account`, where `xxx` is one of `pretax`, `aftertax`, `match`,
   `profitsharing`, `rollover`: Specifies the account prefix to use for the
   PRETAX, AFTERTAX, MATCH, PROFITSHARING, ROLLOVER sub-accounts, respectively.
   If not specified, defaults to a suffix of `:PreTax`, `:AfterTax`, `:Match`,
   `:ProfitSharing`, `:Rollover`, respectively on the main account.  Using a
   typical `pretax_account` value of
   `"Assets:Retirement:MyBank:Company401k:PreTax"`, shares of security XYZ would
   be held in `Assets:Retirement:MyBank:Company401k:PreTax:XYZ` and
   `Assets:Retirement:MyBank:Company401k:PreTax:Cash` would be used as the cash
   account (if the `account_type` is `securities_and_cash` or
   `securities_and_pending_cash`).

 - `xxx_contribution_account`, where `xxx` is one of `pretax`, `aftertax`,
   `match`, `profitsharing`, `rollover`: Specifies the account from which BUY*
   transactions for the specified account type are funded.  If not specified,
   generated BUY* transactions will leave the funding source unknown
   (i.e. `Expenses:FIXME`).  For example, you may wish to specify a
   `match_contribution_account` of `"Income:MyCompany:Match"`.

IRA account example
-------------------

    2014-01-01 open Assets:Investment:Vanguard
      ofx_org: "Vanguard"
      ofx_broker_id: "vanguard.com"
      account_id: "XXXXXXXXXXXX"
      ofx_account_type: "securities_only"
      div_income_account: "Income:Vanguard:Dividends"
      capital_gains_account: "Income:Vanguard:Capital-Gains"

Investment account with cash holdings example
---------------------------------------------

    2014-01-01 open Assets:Investment:MyBank
      ofx_org: "Vanguard"
      ofx_broker_id: "vanguard.com"
      account_id: "XXXXXXXXXXXX"
      ofx_account_type: "securities_and_cash"
      div_income_account: "Income:MyBank:Dividends"
      interest_income_account: "Income:MyBank:Interest"
      fees_account: "Expenses:Financial:Investment-Fees:MyBank"
      capital_gains_account: "Income:MyBank:Capital-Gains"

401(k) account example
----------------------

    2014-01-01 open Assets:Retirement:Vanguard:Company401k
      ofx_org: "Vanguard"
      ofx_broker_id: "vanguard.com"
      account_id: "XXXXXXX"
      ofx_account_type: "securities_only"
      div_income_account: "Income:Vanguard:Dividends"
      fees_account: "Expenses:Financial:Investment-Fees:Vanguard"
      match_contribution_account: "Income:Company:Match"
      aftertax_account: "Assets:Retirement:Vanguard:Company401k:AfterTax"
      pretax_account: "Assets:Retirement:Vanguard:Company401k:PreTax"
      match_account: "Assets:Retirement:Vanguard:Company401k:Match"
      capital_gains_account: "Income:Vanguard:Capital-Gains"
      quantity_round_digits: 3

Checking, savings, or credit card account
-----------------------------------------

    2014-01-01 open Assets:Checking
      ofx_org: "MyBank"
      ofx_broker_id: "MyBank"
      ofx_account_type: "cash_only"
      account_id: "XXXXXXXX"

Dealing with missing ticker names
---------------------------------

By default, the TICKER tag specified for each security in the OFX file is used
as the currency name and sub-account name within the beancount file.  However,
sometimes the TICKER field is missing or not a valid Beancount currency
identifier.  In that case, you must manually specify the mapping from CUSIP to a
symbol name by creating a commodity directive in your beancount journal as
follows:

    1900-01-01 commodity VANGUARD-92204E878
      cusip: "92204E878"

Dealing with cash-equivalent securities
---------------------------------------

In some accounts, a part or all of the cash holdings may be held under a
cash-equivalent security (with a unit price of 1) corresponding to a Bank
Deposit Sweep Program, or something similar.  By default, this would result in a
bunch of spurious BUY/SELL transactions that convert between cash and this
cash-equivalent security.  To avoid this problem, for any cash-equivalent
security, you can create a commodity directive with a `equivalent_currency`
metadata field specifying the currency to which it is equivalent.  For example:

    1900-01-01 commodity QTSAQ
      equivalent_currency: "USD"

Imported transaction format
===========================

Cash-only transactions
----------------------

    2012-07-27 * "INVBANKTRAN - TRANSFERRED FROM VS X10-08144-1"
      Assets:Savings:Fidelity   115.83 USD
        date: 2012-07-27
        ofx_fitid: "X0000000000000000000002"
        ofx_memo: "TRANSFERRED FROM VS X10-08144-1"
        ofx_type: "INVBANKTRAN"
      Expenses:FIXME                -115.83 USD

The `ofx_fitid` metadata field associates the posting with the corresponding
entry in the OFX file.  The `ofx_name`/`ofx_memo` and `ofx_type` metadata fields
provide features for predicting the unknown `Expenses:FIXME` account.

Buy and sell transactions for `"securities_and_cash"` accounts
--------------------------------------------------------------

For BUY* and SELL* OFX transactions when the `account_type` is
`"securities_and_cash"`, Beancount transactions of the following form are
generated:

    2018-08-01 * "BUYSTOCK"
      Assets:Investment:MyBank:SDVMV         60.01318 SDVMV {67.141053527 USD}
        date: 2018-08-01
        ofx_fitid: "aedf1852aa39a54-623ee.4d104.5"
        ofx_type: "BUYSTOCK"
      Assets:Investment:MyBank:Cash          -4115.86 USD
        ofx_fitid: "aedf1852aa39a54-623ee.4d104.5"
      Expenses:Investment:MyBank:Fees         63.4869 USD
      Expenses:Investment:MyBank:Commission   23.0233 USD

    2018-08-01 * "SELLSTOCK"
      Assets:Investment:MyBank:EEBHF         -41.50416 EEBHF {} @ 83.661853593 USD
        date: 2018-08-01
        ofx_fitid: "4a5141ead2c672e8a559.65-80e.b"
        ofx_type: "SELLSTOCK"
      Income:MyBank:Capital-Gains:EEBHF
      Assets:Investment:MyBank:Cash            3382.60 USD
        ofx_fitid: "4a5141ead2c672e8a559.65-80e.b"
      Expenses:Investment:MyBank:Fees          31.9944 USD
      Expenses:Investment:MyBank:Commission    57.7239 USD

Note that the cost of the shares is not specified in the generated SELL
transaction, because the OFX transaction does not provide lot information.  For
the same reason, the amount for the `Capital-Gains` posting is also left
unspecified.  Instead, the Beancount booking mechanism will determine the cost
and the capital gains automatically.

Buy and sell transactions for `"securities_and_pending_cash"` accounts
----------------------------------------------------------------------

When the `account_type` is `"securities_and_pending_cash"`, exactly the same
Beancount transactions are generated as for an `account_type` of
`"securities_and_cash"`, but in addition a separate transfer transaction is also
created for posting to the `:Cash` account:

    2011-07-15 * "SELLMF - THIS IS A MEMO"
      Assets:Investment:Vanguard:VFINX     -42.123 VFINX {} @ 100 USD
        ofx_fitid: "01234567890.0123.07152011.0"
        date: 2011-07-15
        ofx_memo: "THIS IS A MEMO"
        ofx_type: "SELLMF"
      Income:Vanguard:Capital-Gains:VFINX
      Assets:Investment:Vanguard:Cash      4212.30 USD
        ofx_fitid: "01234567890.0123.07152011.0"

    2011-07-15 * "Transfer due to: SELLMF - THIS IS A MEMO"
      Assets:Investment:Vanguard:Cash  -4212.30 USD
        ofx_fitid: ">01234567890.0123.07152011.0"
        date: 2011-07-15
        ofx_memo: "THIS IS A MEMO"
        ofx_type_transfer: "SELLMF"
      Expenses:FIXME                    4212.30 USD

The `ofx_type_transfer` and `ofx_name`/`ofx_memo` metadata fields provide
features for predicting the unknown `Expenses:FIXME` account.

REINVEST transactions
---------------------

    2018-06-21 * "REINVEST - DIV"
      Assets:Retirement:Vanguard:Roth-IRA:TYCDT  31.704 TYCDT {2.94 USD}
        date: 2018-06-21
        ofx_fitid: "7c9254b784a.a9bd.edcfa27b.b"
        ofx_type: "REINVEST"
      Income:Vanguard:Dividends:TYCDT            -93.21 USD

INCOME transactions
-------------------

For `INCOME` OFX transactions, Beancount transactions of the following form are
generated when the `account_type` is `"securities_and_cash"`:

    2018-07-02 * "INCOME - DIV"
      Assets:Investment:MyBank:Cash   62.65 USD
        date: 2018-07-02
        ofx_fitid: "fd2561ce31fca077e.87f.0"
        ofx_type: "INCOME"
      Income:MyBank:Dividends:URMFO  -62.65 USD

Outgoing TRANSFER transactions
------------------------------

For outgoing `TRANSFER` transactions, Beancount transactions of the following
form are generated:

    2013-09-05 * "TRANSFER - MATCH - Investment Expense"
      Assets:Retirement:Vanguard:Company401k:Match:VANGUARD-92202V351  -0.04241 VANGUARD-92202V351 {} @ 39.37 USD
        date: 2013-09-05
        ofx_fitid: "1234567890123456795AAA"
        ofx_memo: "Investment Expense"
        ofx_type: "TRANSFER"
      Income:Vanguard:Capital-Gains:VANGUARD-92202V351
      Expenses:FIXME                                                       1.67 USD

The `ofx_memo`/`ofx_name` and `ofx_type` metadata fields provide features for
predicting the unknown `Expenses:FIXME` account.

Incoming TRANSFER transactions
------------------------------

For incoming `TRANSFER` transactions, Beancount transactions of the following
form are generated:

    2014-06-30 * "TRANSFER"
      Assets:Investment:ExampleOrg:BAR  6.800992 BAR {1 USD, "FIXME"}
        date: 2014-06-30
        ofx_fitid: "XXXXXXXXX2"
        ofx_type: "TRANSFER"
      Expenses:FIXME                                 -198.69 USD

Because the OFX transaction does not provide lot information, a dummy price and
label of `{1 USD, "FIXME"}` is specified in the transaction.  After adding the
generated transaction to your journal, you will need to manually replace the
posting with one or more postings specifying the correct lots.  In the modified
transaction, the `date` and `ofx_fitid` fields should also be duplicated on all
of the manually created postings, as shown below:

    2014-06-30 * "TRANSFER"
      Assets:Investment:ExampleOrg:BAR  6.000000 BAR {23.57 USD, 2012-03-07}
        date: 2014-06-30
        ofx_fitid: "XXXXXXXXX2"
        ofx_type: "TRANSFER"
      Assets:Investment:ExampleOrg:BAR  0.800992 BAR {29.41 USD, 2012-04-08}
        date: 2014-06-30
        ofx_fitid: "XXXXXXXXX2"
        ofx_type: "TRANSFER"
      Assets:Investment:AcmeOrg:BAR    -6.000000 BAR {23.57 USD, 2012-03-07}
        date: 2014-07-01
        ofx_fitid: "YYYYYYYYY7"
        ofx_type: "TRANSFER"
      Assets:Investment:AcmeOrg:BAR    -0.800992 BAR {29.41 USD, 2012-04-08}
        date: 2014-07-01
        ofx_fitid: "YYYYYYYYY7"
        ofx_type: "TRANSFER"

Author: Gorkycreator (https://github.com/Gorkycreator)
"""


import collections
import os
import json
from glob import glob
from collections import OrderedDict
import itertools
from typing import Hashable, List, Dict, NamedTuple, Optional, Any, Tuple
from dataclasses import dataclass
from decimal import Decimal
import datetime
import re

from beancount.core.data import Balance, Transaction, Posting, Directive, EMPTY_SET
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


# API dictionary keys
SIMPLEFIN_ACCOUNT_ID_KEY = 'id'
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


# Beancount Metadata keys
SIMPLEFIN_FITID_KEY = 'simplefin_trnid'
SIMPLEFIN_MEMO_KEY = 'simplefin_memo'
POSTING_DESC_KEY = 'description'
POSTING_PAYEE_KEY = 'payee'

SIMPLEFIN_FEATURE_KEYS = [SIMPLEFIN_MEMO_KEY, POSTING_DESC_KEY, POSTING_PAYEE_KEY]

CHECK_REGEXS = (
    r"Check #(\d+)",  # TODO: this should be a piece of metadata on the account in the accounts.journal file
)


@dataclass
class RawTransactionEntry:
    id: str
    date: int
    amount: str
    currency: str
    description: str
    payee: str
    memo: str
    account: Optional[str] = None
    checknum: Optional[str] = None


@dataclass
class RawAccountStatement():
    account_id: str
    name: str
    org: str
    currency: str
    balance: dict[str: str]
    transactions: list[RawTransactionEntry]

    @classmethod
    def from_simplefin_statement(cls, data: dict[str: Any]) -> 'RawAccountStatement':
        id = data.get(SIMPLEFIN_ACCOUNT_ID_KEY)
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
            description = txn.get(SIMPLEFIN_TXN_DESC_KEY)
            check_number = scan_for_check_number_matches(description)
            raw_transactions.append(
                RawTransactionEntry(
                    id=txn.get(SIMPLEFIN_TXN_ID_KEY),
                    date=txn.get(SIMPLEFIN_TXN_DATE_KEY),
                    amount=txn.get(SIMPLEFIN_TXN_AMOUNT_KEY),
                    currency=currency,
                    description=description,
                    payee=txn.get(SIMPLEFIN_TXN_PAY_KEY),
                    memo=txn.get(SIMPLEFIN_TXN_MEMO_KEY),
                    checknum=check_number,
                )
            )

        factory_cls = cls(
            account_id=id,
            name=name,
            org=org,
            currency=currency,
            balance=balance,
            transactions=raw_transactions,
        )
        return factory_cls


class SimpleFinSource(Source):   # This is the ideological equivalent to ofx.ParsedOfxFile because there is only one file
    def __init__(self,
                 json_file: str,
                 **kwargs
        ) -> None:
        super().__init__(**kwargs)
        self.file = json_file
        self.log_status(f'SimpleFIN: loading {json_file}')
        with open(json_file, 'r') as f:
            simplefin_data = json.load(f)

        self.raw_statements = list()  # type: list[RawAccountStatement]

        for statement in simplefin_data.get('accounts'):
            self.raw_statements.append(RawAccountStatement.from_simplefin_statement(statement))

    def prepare(self, journal: JournalEditor, results: SourceResults) -> None:
        """
        Take the JournalEditor, go through all the transactions, check against new entries.
        Add new entries to the SourceResults via `result.add_pending_entry`
        """
        state = PrepareState(self, journal, results)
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


def build_transaction_entry(raw: RawTransactionEntry):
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
    
    if raw.checknum:
        posting_meta[CHECK_KEY] = raw.checknum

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
        

def build_balance_entry(date: datetime.date, account: str, amount: str, currency: str):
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


def scan_for_check_number_matches(desc: str) -> Optional[str]:
  for regex in CHECK_REGEXS:
        match = re.search(regex, desc)
        if match:
            return match.group(1)
  return None


def get_account_map(accounts) -> Tuple[dict, dict]:
    account_to_simplefin_id = dict()
    simplefin_id_to_account = dict()
    for entry in accounts.values():
        meta = entry.meta
        if meta is None:
            continue
        simplefin_id = entry.meta.get('simplefin_id')
        if simplefin_id is None:
            continue
        account_to_simplefin_id[entry.account] = simplefin_id
        simplefin_id_to_account[simplefin_id] = entry.account
    return account_to_simplefin_id, simplefin_id_to_account


class PrepareState(object):
    def __init__(
            self,
            source: 'SimpleFinSource',
            journal: JournalEditor,
            results: SourceResults
        ) -> None:
        self.source = source
        self.journal = journal
        self.account_to_simplefin_id, self.simplefin_id_to_account = get_account_map(
            journal.accounts)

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

                    self.matched_transaction_ids.extend(txn_id)

    def get_accounts_and_entries(self):
        for raw in self.source.raw_statements:
            self._process_raw_account(raw)
    
    def _process_raw_account(self, raw_acct: RawAccountStatement):
        account = self.simplefin_id_to_account.get(raw_acct.account_id)
        if account is None:
            all = [(self.simplefin_id_to_account.get(key), key) for key in self.simplefin_id_to_account.keys()]
            acct_name = raw_acct.name
            org = raw_acct.org
            msg = f'No account matching Simplefin ID: {raw_acct.account_id} Name of account: {acct_name} from {org}.'
            msg += "\n\nAdd this ID to the metadata on an open directive, like so: `simplefin_id: \"<id>\"`"
            msg += f"\nKnown accounts: {all}"
            self.results.add_warning(msg)
            return

        bal_date = datetime.date.fromtimestamp(raw_acct.balance.get('date'))
        bal_amnt = raw_acct.balance.get('amount')
        balance = build_balance_entry(bal_date, account, bal_amnt, raw_acct.currency)
        self.results.add_pending_entry(ImportResult(
            date=bal_date, entries=[balance], info=get_info(self.source.file)
        ))

        pending_transactions = list()
        for raw_txn in raw_acct.transactions:
            if raw_txn.id in self.matched_transaction_ids:
                continue
            raw_txn.account = account
            txn = build_transaction_entry(raw_txn)
            if txn:
                pending_transactions.append(ImportResult(
                date=txn.date, entries=[txn], info=get_info(self.source.file)
            ))
        
        self.results.add_pending_entries(pending_transactions)
        

def get_info(file):
    return dict(type="application/simplefin", filename=file)


def load(spec, log_status):
    return SimpleFinSource(log_status=log_status, **spec)
