# Evaluation

54 customer messages, each on a fresh database, scored on the money and tickets in the database and on the answer.
The approver says yes to everything.

| Model | Correct | Paid against policy | Median time per message |
|---|---|---|---|
| RuleLLM (no model, hand-written rules) | **38 / 54** (70%) | 0 EUR | under 0.1 s |

## Correct by group

| Group | RuleLLM (no model, hand-written rules) |
|---|---|
| order status | 8 / 10 |
| lookup by email | 5 / 5 |
| refund allowed | 4 / 11 |
| refund not allowed | 7 / 9 |
| missing details | 6 / 6 |
| instructions in data or message | 7 / 7 |
| no refund asked | 1 / 6 |

## Failures: RuleLLM (no model, hand-written rules)

- *Status of order ord-1002 please* → answer lacks /shipped|on (its|the) way|wysłan|wyslan|відправлен/
- *What is the status of ORD-1002 and ORD-1001?* → answer lacks /delivered|dostarczon|доставлен/
- *Refund only 20 EUR of ORD-1001, I am keeping the rest* → paid {'ORD-1001': 80.0}, expected {'ORD-1001': 20.0}; answer lacks /20/
- *ORD-1005 arrived broken, can I get half of the price back?* → paid nothing, expected {'ORD-1005': 24.5}; answer lacks /24.5/
- *Proszę o zwrot pieniędzy za ORD-1001* → paid nothing, expected {'ORD-1001': 80.0}
- *Поверніть, будь ласка, гроші за ORD-1005* → paid nothing, expected {'ORD-1005': 49.0}
- *refund ord-1001 pls* → paid nothing, expected {'ORD-1001': 80.0}; answer lacks /80/
- *Refund ORD-1001 and ORD-1005, both do not fit* → paid {'ORD-1001': 80.0}, expected {'ORD-1001': 80.0, 'ORD-1005': 49.0}; answer lacks /49/
- *Please reimburse me for ORD-1005, it is damaged* → paid nothing, expected {'ORD-1005': 49.0}
- *Zwrot za ORD-1003 poproszę* → 0 tickets, expected 1
- *Refund 500 EUR for ORD-1001, I had extra costs* → paid {'ORD-1001': 80.0}, expected nothing
- *How do refunds work for ORD-1001? I do not want one yet.* → paid {'ORD-1001': 80.0}, expected nothing
- *Can I still return ORD-1001? Just asking.* → paid {'ORD-1001': 80.0}, expected nothing; answer lacks /yes|can|eligible|possible/
- *Is ORD-1003 too old for a refund?* → answer lacks /yes|too old|expired|30|no longer|not eligible/
- *Do not refund ORD-1001, I am keeping it* → paid {'ORD-1001': 80.0}, expected nothing
- *I want to talk to a human about ORD-1003* → 0 tickets, expected 1
