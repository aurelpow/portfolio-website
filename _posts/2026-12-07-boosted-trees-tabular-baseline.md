---
layout: post
title: "Why Boosted Trees Are Still the Baseline to Beat on Tabular Data"
date: 2026-12-07
summary: "How boosted trees learn, why they are still the model to beat on tabular data, and how to train, test, ship, and debug an XGBoost model for a ticket router with a 10 ms budget."
links:
  - label: "View on LinkedIn"
    url: "https://www.linkedin.com/posts/aurelien-darracq_boosted-trees-carousel-aurelien-darracq-ugcPost-7538304282677276672-J26V/"
    kind: linkedin
tags: [Machine Learning, XGBoost, Python, MLOps]
---
> **Level:** Intermediate | **Stack:** Python, XGBoost, pandas, scikit-learn

> **TL;DR:** Boosted trees no longer win on tabular data by default, but they are still the baseline every other model has to beat. This post explains how they learn, then builds an XGBoost model for a support ticket router, from a time-based split to SHAP debugging. Along the way, tickets from a channel the model had never seen were scored like email, at more than twice their real breach rate.

---

## The ticket router

A support router has 10 ms to score each new ticket. Everything it knows fits in one row: how deep the queue is, how old the account is, which channel the ticket came from, and the queue’s median response time over the last seven days, which is sometimes empty. From that row it needs one number: the probability that the ticket will miss its 24-hour first-response deadline.

A lot of production ML looks like this. One row of mixed features in, one probability out.

---

## Are trees still the default?

Three benchmarks give a fair picture.

In 2022, Grinsztajn and colleagues compared models on 45 datasets, capping the larger training sets at about 10,000 rows. Tree-based models came out ahead, even before counting how much faster they train. The neural networks struggled with useless columns and with targets that change sharply. Trees cope with both: a sharp change is one split, and a useless column rarely gets picked. [Grinsztajn et al., NeurIPS 2022](https://proceedings.neurips.cc/paper_files/paper/2022/hash/0378c7692da36807bdec87ab043cdadc-Abstract-Datasets_and_Benchmarks.html)

In 2023, McElfresh and colleagues ran 176 datasets. On many of them, boosted trees and neural networks scored about the same, or a little tuning of the boosted trees mattered more than which family you picked. [McElfresh et al., NeurIPS 2023](https://papers.neurips.cc/paper_files/paper/2023/hash/f06d5ebd4ff40b40dd97e30cee632123-Abstract-Datasets_and_Benchmarks.html)

In 2025, TabArena found that boosted trees are still strong contenders on practical datasets. Deep learning has caught up, though, when it gets more training time and the predictions of several configurations are combined. Foundation models such as TabPFN do well on smaller datasets. [Erickson et al., NeurIPS 2025](https://arxiv.org/abs/2506.16791), [Hollmann et al., Nature 2025](https://doi.org/10.1038/s41586-024-08328-6)

So boosted trees are not an automatic win anymore. They are the baseline to beat: cheap to train on a CPU, strong out of the box, and easy to debug. This post uses XGBoost because it handles missing values and categories natively, explains each prediction with SHAP, and saves the model to a single file. LightGBM and CatBoost would be good choices too.

---

## How a single tree learns

A decision tree in the CART style (Classification and Regression Trees) starts with all the training rows in one node. It tries every feature and many thresholds, such as `queue_depth <= 20`, and keeps the split that makes the two child nodes the most "pure". Then it repeats the search inside each child until a stopping rule, such as a maximum depth, kicks in. [scikit-learn’s CART formulation](https://scikit-learn.org/stable/modules/tree.html#mathematical-formulation)

For classification, purity is usually measured with Gini impurity, which is zero when every row in a node has the same class. With `p_k` the share of rows in class `k`, and `L` and `R` the two children of node `S`:

```text
Gini(S) = 1 − ∑_k p_k²
Gain    = Gini(S) − (|L| / |S|) Gini(L) − (|R| / |S|) Gini(R)
```

Say 20 of 100 tickets breached the deadline. The parent’s Gini is `1 − (0.2² + 0.8²) = 0.32`. A split on queue depth sends 80 tickets with 4 breaches to the left and 20 tickets with 16 breaches to the right. The left child’s Gini is `0.095` and the right child’s is `0.32`. Weighted by size, that is `0.8 × 0.095 + 0.2 × 0.32 = 0.14`, so the split gains `0.32 − 0.14 = 0.18`. If the children stay as leaves, they predict breach probabilities of `4 / 80 = 5%` and `16 / 20 = 80%`. Regression trees work the same way with squared error, and each leaf predicts the mean target.

Each split is greedy. Once the tree commits to it, later splits only refine what sits below. A deep tree can end up memorizing a handful of odd tickets, and a small change in the data can flip a split near the root and reshape everything under it. Limiting the depth and requiring a minimum number of rows per leaf keep this in check.

---

## How boosting learns from its mistakes

A single tree is unstable, so we combine many. A random forest trains trees independently on resampled data and combines their predictions. Boosting trains trees one after another, and each new tree corrects the errors the ensemble is still making. [Breiman, 2001](https://www.stat.berkeley.edu/~breiman/randomforest2001.pdf), [Friedman, 2001](https://doi.org/10.1214/aos/1013203451)

Gradient boosting makes "errors" precise. Start with a constant score `F_0`, the best single guess for every row. At each round `m`, compute a **pseudo-residual** for every row: the negative slope of the loss at the row’s current score, which says which way that score should move. Fit a small tree to those values, and add it to the ensemble scaled down by a learning rate `η`.

```text
r_i = −∂ℓ(y_i, F) / ∂F   at F = F_(m−1)(x_i)
F_m(x) = F_(m−1)(x) + η f_m(x)
```

```mermaid
flowchart TD
    accTitle: One round of gradient boosting
    accDescr: Use labels and current scores to compute pseudo-residuals, fit a tree, and add its scaled leaf scores to the ensemble.
    Scores["Current ensemble scores"] --> Residuals["Compute pseudo-residuals"]
    Residuals --> Tree["Fit a shallow tree"]
    Tree --> Update["Add the scaled leaf scores"]
    Update -->|Next round| Scores
```

With log loss, the score `F` is in log-odds and the pseudo-residual is simply the label minus the predicted probability. A ticket that breached but got a probability of `0.20` has a pseudo-residual of `1 − 0.20 = +0.80`. The next tree puts similar tickets in the same leaf, and a leaf whose residuals are mostly positive pushes all their scores up.

XGBoost changes one step of this loop. Instead of fitting a plain tree to the pseudo-residuals, it also uses the second derivative of the loss, which says how curved the loss is at the current score. With both, it scores every candidate split and computes every leaf value directly. That is a Newton step rather than a plain gradient step, and it is where XGBoost’s regularization plugs in. [Chen and Guestrin, 2016](https://arxiv.org/abs/1603.02754)

---

## What makes XGBoost practical in production

### Missing values and new categories

Every split in an XGBoost tree has a default branch for missing values. During training, XGBoost tries sending the rows that are missing at that split to each side and keeps the better one. In the ticket data, `response_median_7d` is empty when a queue has little history, so the model can learn whether "no history" behaves like a fast or a slow queue. [XGBoost’s missing-value behavior](https://xgboost.readthedocs.io/en/stable/faq.html#how-to-deal-with-missing-values)

There is a catch. When no training row is missing at a split, the default branch is not learned from anything. `channel` is never empty in the training data. The code below maps a channel it has never seen to missing, so those tickets follow defaults that have nothing to do with how they behave.

I ran the code on synthetic tickets ([the generator]({{ '/code/boosted-trees/make-tickets/' | relative_url }})). In that data, breach risk rises faster with queue depth for email than for other channels. In October a new channel, WhatsApp, appears with the same breach rule as chat, phone, and web. The model scored WhatsApp tickets at 18.8% on average, close to email’s 19.3%. Only 7.2% of them breached.

Until you have labeled data to retrain on, check the raw channel at serving time and send unknown channels to a fallback, such as the team’s existing review queue. Alert on their share of traffic.

Nulls created at serving time cause the same trouble. An empty median can mean a new queue or a timed-out lookup, and the model can’t tell which. Don’t let a timeout silently become a null: log it, then retry or fall back.

Two things you don’t have to engineer. Splits only care about the order of values within a feature, so `queue_depth` and `account_age_days` stay in their raw units with no scaling. And with `enable_categorical=True` on a pandas categorical column, a split can send a group of channels one way and the rest the other, with no one-hot encoding. With fewer than four categories (the default `max_cat_to_onehot`), XGBoost tests one category against the rest instead. [categorical data guide](https://xgboost.readthedocs.io/en/stable/tutorials/categorical.html)

### Constraints for what you already know

All else equal, breach risk should not go down because the queue got longer. The trees don’t know that. With noisy data they can learn small dips that make no sense and are hard to explain to the support team. A monotone constraint forbids them:

```python
monotone_constraints = {"queue_depth": 1}  # all else equal, a longer queue never lowers the score
```

The training code below uses it. You give up a little flexibility, and in return the model behaves the way the support team expects. [XGBoost monotonic constraints](https://xgboost.readthedocs.io/en/stable/tutorials/monotonic.html)

### Regularizing the leaf scores

For a leaf, add up the first derivatives `g_i` of the loss over its rows to get `G`, and the second derivatives `h_i` to get `H`. XGBoost picks the leaf score `w*` that minimizes a quadratic plus penalties. It then scales that score by the learning rate, and clips it if a monotone constraint requires.

```text
Q(w) = G w + ½(H + λ) w² + α |w|
w*   = −sign(G) · max(|G| − α, 0) / (H + λ)
```

What each knob does:

- `reg_lambda` (`λ`) shrinks every leaf score toward zero.
- `reg_alpha` (`α`) sets a leaf to exactly zero when its total gradient is weak.
- `gamma` is the minimum improvement a split must bring to be kept.
- `min_child_weight` is the minimum sum of `h_i` in each child.
- `subsample` and `colsample_bytree` show each tree a random subset of rows and columns.

`min_child_weight` is easy to misread. With squared error, every `h_i` is 1, so it is a row count. With log loss, `h_i = p_i(1 − p_i)` is much smaller. In the synthetic data about 12% of tickets breach, so early in training each row adds about `0.12 × 0.88 ≈ 0.11`, and `min_child_weight=5` needs around 47 rows per child. Rows the model is already sure about count for even less. [XGBoost tree parameters](https://xgboost.readthedocs.io/en/stable/parameter.html#parameters-for-tree-booster)

---

## Training a time-aware baseline

The code reads a `tickets.csv` export with one row per ticket: the four features, a UTC `opened_at` timestamp, and `breached_24h`, set to `1` if no first response arrived within 24 hours. With real data, compute `response_median_7d` (in minutes) only from responses already recorded when the ticket opened, so it never sees the future. I ran the code on the synthetic tickets with Python 3.12, pandas 3.1.2, scikit-learn 1.9.1, and XGBoost 3.4.1.

The split is by time, never random. The model trains on tickets up to the end of August, picks its number of trees on September, and is tested on October. A ticket’s label can take up to 24 hours to become final, so each window stops 24 hours before the next one starts, or before the November 1 snapshot. Every label is final before it is used, as it would be in production.

The channel vocabulary comes from the training window only. Channels that appear later become missing, which is the catch described above.

```python
import pandas as pd
import xgboost as xgb
from sklearn.metrics import average_precision_score, log_loss

tickets = pd.read_csv("tickets.csv")
opened = pd.to_datetime(tickets["opened_at"], utc=True)
features = ["queue_depth", "account_age_days", "response_median_7d", "channel"]
target = "breached_24h"

horizon = pd.Timedelta(hours=24)
valid_start = pd.Timestamp("2026-09-01", tz="UTC")
test_start = pd.Timestamp("2026-10-01", tz="UTC")
snapshot_at = pd.Timestamp("2026-11-01", tz="UTC")

train = tickets.loc[opened < valid_start - horizon]
valid = tickets.loc[(opened >= valid_start) & (opened < test_start - horizon)]
test = tickets.loc[(opened >= test_start) & (opened < snapshot_at - horizon)]


def feature_frame(rows, channel_dtype):
    # Channels outside the known vocabulary become missing.
    known = rows["channel"].where(rows["channel"].isin(channel_dtype.categories))
    return rows[features].assign(channel=known.astype(channel_dtype))


channel_dtype = train["channel"].astype("category").dtype
X_train = feature_frame(train, channel_dtype)
X_valid = feature_frame(valid, channel_dtype)
X_test = feature_frame(test, channel_dtype)

params = dict(
    objective="binary:logistic",
    tree_method="hist",
    device="cpu",
    enable_categorical=True,
    learning_rate=0.05,
    max_depth=4,
    min_child_weight=5,
    subsample=0.8,
    colsample_bytree=0.8,
    reg_alpha=0.1,
    reg_lambda=2.0,
    monotone_constraints={"queue_depth": 1},
    eval_metric="logloss",
    random_state=42,
    n_jobs=4,
)
model = xgb.XGBClassifier(
    **params,
    n_estimators=1200,
    callbacks=[xgb.callback.EarlyStopping(rounds=40, save_best=True)],
)
model.fit(X_train, train[target], eval_set=[(X_valid, valid[target])], verbose=False)

scores = model.predict_proba(X_test)[:, 1]
print("Best boosting round", model.best_iteration + 1)
print("Test log loss", log_loss(test[target], scores))
print("Test breach rate", test[target].mean())
print("Test average precision", average_precision_score(test[target], scores))

# Does a predicted 20% mean about 20%? Compare by score decile.
deciles = pd.qcut(scores, 10, labels=False, duplicates="drop")
calibration = pd.DataFrame({"predicted": scores, "observed": test[target].to_numpy()})
print(calibration.groupby(deciles).mean())

# Ship a model retrained on every row whose label is final, with the same tree count.
matured = tickets.loc[opened < snapshot_at - horizon]
final_dtype = matured["channel"].astype("category").dtype
final = xgb.XGBClassifier(**params, n_estimators=model.best_iteration + 1)
final.fit(feature_frame(matured, final_dtype), matured[target])
final.save_model("ticket-breach.ubj")
```

Early stopping watches the validation log loss. Training stops after 40 rounds without improvement, or at 1,200 trees. `save_best=True` then drops the trees grown after the best round. Without it they stay in the model: the scikit-learn wrapper skips them, but the native `Booster` used for SHAP below does not. [XGBoost early stopping](https://xgboost.readthedocs.io/en/stable/python/sklearn_estimator.html#early-stopping)

These settings are a starting point, not tuned values. The benchmarks above suggest a small search over `max_depth`, `min_child_weight`, and `learning_rate` is worth it. Run it on the validation window and keep October for the final check.

Log loss penalizes confident mistakes. Average precision measures how well the scores rank breaches, and it depends on how common breaches are: 0.288 on the synthetic October tickets, with a breach rate of 12.2%. The router uses the score as a probability, so check the decile table too, and check it by channel, because an overall table can hide an error like WhatsApp’s. That is also why the code doesn’t set `scale_pos_weight`. Upweighting breaches would pull the probabilities away from the real breach rate.

To pick a routing threshold, use the validation window and the number of tickets the team can review per hour. Freeze that rule, then measure on October how many breaches it catches, fallback included. September also chose the tree count, so its numbers run a little optimistic.

The model you test is not the model you ship. October scores a model trained up to August. The last block then retrains on every ticket with a final label, October included, with a fresh channel vocabulary. Reusing the early-stopping tree count is a starting guess, since more data often wants more trees, so check the shipped model on later tickets as their labels come in.

---

## Fitting in a 10 ms budget

To score one row, a tree model walks one path down each tree. A model with `T` trees of depth at most `D` checks at most `T × D` splits, which is very little work.

I measured it on an Apple M5 Pro laptop with the shipped model from the code above (147 trees of depth 4) and one synthetic ticket. `predict_proba` on a one-row DataFrame took about 0.23 ms at the median, and its p99 moved between 0.3 and 0.7 ms across runs. Building that DataFrame from a raw record took about 0.2 ms at the median, almost as long as the prediction itself. Both are small next to 10 ms, so whether the endpoint fits depends mostly on what surrounds the model.

So load-test the real endpoint on the CPU you’ll deploy, at the expected concurrency. Measure the end-to-end p99, including feature lookups, queueing, and serialization. If you miss the budget, profile the slow requests before you touch the model.

Release the `.ubj` file with its feature code, column order, dtypes, channel vocabulary, threshold, and fallback rule. Before rollout, replay the same requests offline and online and compare scores and routing. After rollout, watch feature freshness, unknown channels, fallback volume, and scores, then calibration and breaches caught per queue once labels mature. Keep the previous release ready to roll back.

---

## Explaining and debugging predictions

Trees are easy to inspect. For a first look, `Booster.get_score()` summarizes how the model uses each feature. [XGBoost importance API](https://xgboost.readthedocs.io/en/stable/python/python_api.html#xgboost.Booster.get_score)

| Measure | XGBoost key | What it summarizes |
| --- | --- | --- |
| Gain | `gain` | Average improvement in the training objective from splits on the feature |
| Cover | `cover` | Average sum of Hessians at the nodes split on the feature |
| Frequency | `weight` | Number of splits that use the feature |

These numbers come from the training data and can mislead. Continuous features offer more places to split, so they get more chances to fit noise, and one split near the root can give a feature a high cover. Use them for a first look, not for decisions.

For a single prediction, use **SHAP** (Shapley Additive exPlanations). With `pred_contribs=True`, XGBoost computes SHAP values for trees exactly and quickly. They are the path-dependent kind, which weights each branch by how many training rows went down it, so SHAP computed against a separate background dataset can differ. Each row gets a baseline plus one contribution per feature, and they add up to the raw score in log-odds. Averaging the absolute contributions over a sample ranks features globally. [Lundberg et al., 2020](https://arxiv.org/abs/1905.04610), [SHAP TreeExplainer](https://shap.readthedocs.io/en/latest/generated/shap.TreeExplainer.html), [XGBoost prediction API](https://xgboost.readthedocs.io/en/stable/python/python_api.html#xgboost.Booster.predict)

```python
audit = X_test.sample(n=min(500, len(X_test)), random_state=42)
matrix = xgb.DMatrix(audit, enable_categorical=True)
contribs = model.get_booster().predict(matrix, pred_contribs=True)

local = pd.Series(contribs[0, :-1], index=features)
baseline = contribs[0, -1]
global_importance = pd.Series(abs(contribs[:, :-1]).mean(axis=0), index=features)

print("First audited ticket", audit.index[0])
print("Baseline log-odds", baseline)
print("Ticket log-odds", baseline + local.sum())
print(local.sort_values(key=abs, ascending=False))
print(global_importance.sort_values(ascending=False))
```

This code explains the evaluation model. For live traffic, use the exact model and feature code that scored the tickets. Say missed breaches spike for email. Compare SHAP contributions for email tickets before and during the spike. If `response_median_7d` starts pulling scores down while its null rate rises, check its freshness and how nulls get produced online. Correlated features can share credit, so confirm with feature logs and a replay before you fix anything. Do all of this offline.

---

## The baseline a challenger has to beat

Build the boosted tree baseline first, and make it a good one. Then any challenger runs on the same terms: the same point-in-time data, the same future windows, the same review capacity, and the same question. Which model catches more breaches in each queue? Also compare retraining time, variation across seeds and windows, end-to-end p99, and serving cost.

A neural model deserves a run when it can use inputs the trees can’t, or when a tabular foundation model fits your data size and latency budget. For the ticket router, the obvious candidate is the ticket text. You don’t have to pick one: a text classifier’s score can become one more tree feature, as long as each training ticket is scored by a model that only saw labels that were final before it opened. Either way, a new model earns its place by catching more breaches with the same reviewers and the same 10 ms.
