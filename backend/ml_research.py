"""Optional chronological ML research. Predictions are experimental, not trading signals."""
from __future__ import annotations
import math
from typing import Any


def _features(candles, end: int) -> list[float]:
    closes=[float(c.close) for c in candles[:end+1]]
    highs=[float(c.high) for c in candles[:end+1]]
    lows=[float(c.low) for c in candles[:end+1]]
    opens=[float(c.open) for c in candles[:end+1]]
    c=closes[-1]; prev=closes[-2]
    def ret(n): return c/closes[-n-1]-1 if len(closes)>n and closes[-n-1] else 0.0
    def mean(a): return sum(a)/len(a) if a else 0.0
    def std(a):
        m=mean(a); return math.sqrt(mean([(x-m)**2 for x in a])) if a else 0.0
    ranges=[max(highs[j]-lows[j],abs(highs[j]-closes[j-1]) if j else 0,abs(lows[j]-closes[j-1]) if j else 0) for j in range(max(0,len(closes)-14),len(closes))]
    gains=[max(closes[j]-closes[j-1],0) for j in range(max(1,len(closes)-14),len(closes))]
    losses=[max(closes[j-1]-closes[j],0) for j in range(max(1,len(closes)-14),len(closes))]
    avg_gain=mean(gains); avg_loss=mean(losses)
    rsi=100-(100/(1+avg_gain/max(avg_loss,1e-12)))
    feat=[ret(n) for n in (1,2,3,5,10,20)]
    for n in (5,10,20,50):
        w=closes[-n:]; m=mean(w); feat.extend([(c/m-1) if m else 0, std(w)/abs(m) if m else 0])
    feat.extend([(c-opens[-1])/max(abs(c),1e-12),(highs[-1]-lows[-1])/max(abs(c),1e-12),rsi/100,
                 mean(ranges)/max(abs(c),1e-12), (c-prev)/max(abs(prev),1e-12)])
    return [float(x) if math.isfinite(float(x)) else 0.0 for x in feat]


def run_ml_research(candles, holdout_fraction: float=0.2, random_state: int=17) -> dict[str, Any]:
    if len(candles)<320: raise ValueError("ML research requires at least 320 chronological candles")
    try:
        from sklearn.ensemble import RandomForestClassifier, HistGradientBoostingClassifier
        from sklearn.linear_model import LogisticRegression
        from sklearn.metrics import accuracy_score, balanced_accuracy_score, brier_score_loss, confusion_matrix
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
    except ImportError as exc:
        raise RuntimeError("Install optional ML dependencies: pip install -r requirements-ml.txt") from exc
    X=[]; y=[]
    # Feature row uses candles through i; target is the next candle close direction.
    for i in range(60,len(candles)-1):
        X.append(_features(candles,i)); y.append(int(candles[i+1].close>candles[i].close))
    split=int(len(X)*(1-holdout_fraction))
    if split<150 or len(X)-split<40: raise ValueError("insufficient chronological train/holdout samples")
    x_train,x_test=X[:split],X[split:]; y_train,y_test=y[:split],y[split:]
    if len(set(y_train))<2: raise ValueError("training window contains only one target class")
    models={
        "logistic_regression":make_pipeline(StandardScaler(),LogisticRegression(max_iter=500,class_weight="balanced",random_state=random_state)),
        "random_forest":RandomForestClassifier(n_estimators=180,max_depth=6,min_samples_leaf=5,class_weight="balanced_subsample",random_state=random_state,n_jobs=1),
        "hist_gradient_boosting":HistGradientBoostingClassifier(max_iter=120,max_leaf_nodes=15,l2_regularization=1.0,random_state=random_state)
    }
    reports=[]; probs=[]
    def add_report(name, probabilities):
        p=[min(max(float(v),0.0),1.0) for v in probabilities]
        pred=[int(v>=0.5) for v in p]
        reports.append({"model":name,"holdout_accuracy_pct":round(accuracy_score(y_test,pred)*100,2),
                        "balanced_accuracy_pct":round(balanced_accuracy_score(y_test,pred)*100,2),
                        "brier_score":round(brier_score_loss(y_test,p),5),
                        "confusion_matrix_tn_fp_fn_tp":confusion_matrix(y_test,pred,labels=[0,1]).ravel().tolist(),
                        "holdout_samples":len(y_test),
                        "model_kind":"learned" if name in models else "naive_baseline"})
        return p
    for name,model in models.items():
        model.fit(x_train,y_train)
        p=add_report(name,[z[1] for z in model.predict_proba(x_test)])
        probs.append(float(model.predict_proba([_features(candles,len(candles)-1)])[0][1]))

    # Dependency-free baselines prevent complex models from appearing useful merely
    # because no simple benchmark was included. Both use information available at t.
    baseline_last=[float(y_train[i-1]) if i > 0 else 0.5 for i in range(len(y_test))]
    # The latest observed candle direction is a persistence baseline for next-candle direction.
    baseline_last=[float(int(candles[60+split+i].close > candles[59+split+i].close)) for i in range(len(y_test))]
    add_report("last_candle_direction_baseline",baseline_last)
    momentum=[]
    for i in range(split, len(X)):
        candle_index=60+i
        lookback_start=max(0,candle_index-5)
        first=float(candles[lookback_start].close)
        last=float(candles[candle_index].close)
        momentum.append(0.75 if last>first else 0.25 if last<first else 0.5)
    add_report("five_candle_momentum_baseline",momentum)
    avg=sum(probs)/len(probs)
    return {"models":reports,"baseline_models_included":2,
            "ensemble_up_score_uncalibrated_pct":round(avg*100,2),
            "experimental_bias":"bullish" if avg>=0.55 else "bearish" if avg<=0.45 else "neutral",
            "ensemble_spread_pct":round((max(probs)-min(probs))*100,2),
            "train_samples":len(y_train),"holdout_samples":len(y_test),
            "split":"strict_chronological_no_shuffle","feature_timing":"features through candle t predict candle t+1; latest score uses only closed candles",
            "warning":"Uncalibrated research score, not a probability of profit or a trade signal. Models can overfit and regime-shift; require larger independent walk-forward evaluation before use.",
            "comparison_note":"The ensemble contains only the three learned sklearn models; naive baselines are reported separately and are not blended into its score."}


def run_walk_forward_research(candles, folds: int = 3) -> dict[str, Any]:
    """Expanding-window walk-forward benchmark; never creates trading signals.

    Each fold trains only on observations strictly earlier than its test window.
    A small embargo is unnecessary for one-step labels because each feature row at
    index i targets i+1 and test starts after the final training target.
    """
    if not 2 <= folds <= 5:
        raise ValueError("folds must be between 2 and 5")
    if len(candles) < 420:
        raise ValueError("walk-forward research requires at least 420 chronological candles")
    try:
        from sklearn.ensemble import RandomForestClassifier, HistGradientBoostingClassifier
        from sklearn.linear_model import LogisticRegression
        from sklearn.metrics import accuracy_score, balanced_accuracy_score, brier_score_loss
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
    except ImportError as exc:
        raise RuntimeError("Install optional ML dependencies: pip install -r requirements-ml.txt") from exc

    X=[]; y=[]
    for i in range(60, len(candles)-1):
        X.append(_features(candles, i))
        y.append(int(candles[i+1].close > candles[i].close))
    first_test=max(180, int(len(X)*0.55))
    remaining=len(X)-first_test
    if remaining < folds*30:
        raise ValueError("insufficient samples for requested walk-forward folds")
    sizes=[remaining//folds + (1 if i < remaining%folds else 0) for i in range(folds)]
    model_names=("logistic_regression", "random_forest", "hist_gradient_boosting",
                 "last_candle_direction_baseline", "five_candle_momentum_baseline")
    fold_reports=[]
    start=first_test
    for fold_index, size in enumerate(sizes, 1):
        stop=start+size
        train_x, train_y=X[:start], y[:start]
        test_x, test_y=X[start:stop], y[start:stop]
        if len(set(train_y)) < 2:
            raise ValueError("a walk-forward training window contains only one target class")
        models={
            "logistic_regression":make_pipeline(StandardScaler(), LogisticRegression(max_iter=500, class_weight="balanced", random_state=17)),
            "random_forest":RandomForestClassifier(n_estimators=120, max_depth=6, min_samples_leaf=5, class_weight="balanced_subsample", random_state=17, n_jobs=1),
            "hist_gradient_boosting":HistGradientBoostingClassifier(max_iter=80, max_leaf_nodes=15, l2_regularization=1.0, random_state=17),
        }
        for name, model in models.items():
            model.fit(train_x, train_y)
            probabilities=[float(row[1]) for row in model.predict_proba(test_x)]
            predictions=[int(v >= 0.5) for v in probabilities]
            fold_reports.append({"fold":fold_index,"model":name,"model_kind":"learned",
                "train_samples":len(train_y),"test_samples":len(test_y),
                "accuracy_pct":round(accuracy_score(test_y,predictions)*100,2),
                "balanced_accuracy_pct":round(balanced_accuracy_score(test_y,predictions)*100,2),
                "brier_score":round(brier_score_loss(test_y,probabilities),5)})
        baseline_last=[float(int(candles[60+i].close > candles[59+i].close)) for i in range(start,stop)]
        baseline_momentum=[]
        for i in range(start,stop):
            candle_index=60+i
            first=float(candles[max(0,candle_index-5)].close); last=float(candles[candle_index].close)
            baseline_momentum.append(0.75 if last>first else 0.25 if last<first else 0.5)
        for name, probabilities in ((model_names[3],baseline_last),(model_names[4],baseline_momentum)):
            predictions=[int(v>=0.5) for v in probabilities]
            fold_reports.append({"fold":fold_index,"model":name,"model_kind":"naive_baseline",
                "train_samples":len(train_y),"test_samples":len(test_y),
                "accuracy_pct":round(accuracy_score(test_y,predictions)*100,2),
                "balanced_accuracy_pct":round(balanced_accuracy_score(test_y,predictions)*100,2),
                "brier_score":round(brier_score_loss(test_y,probabilities),5)})
        start=stop

    aggregates=[]
    for name in model_names:
        rows=[r for r in fold_reports if r["model"]==name]
        aggregates.append({"model":name,"model_kind":rows[0]["model_kind"],
            "mean_accuracy_pct":round(sum(r["accuracy_pct"] for r in rows)/len(rows),2),
            "mean_balanced_accuracy_pct":round(sum(r["balanced_accuracy_pct"] for r in rows)/len(rows),2),
            "mean_brier_score":round(sum(r["brier_score"] for r in rows)/len(rows),5),
            "folds":len(rows)})
    return {"method":"expanding_window_walk_forward","fold_count":folds,
        "fold_reports":fold_reports,"aggregates":aggregates,"train_test_order":"strict_chronological_no_shuffle",
        "execution":"paper_only","warning":"Historical research only. No model is promoted to a live signal; results are not a probability of profit and can degrade under regime changes."}


def run_optuna_tuning(candles, trials: int = 12, random_state: int = 23) -> dict[str, Any]:
    """Tune a RandomForest inside the training period, then score once on untouched holdout.

    Optuna is an optional dependency. The outer chronological holdout is never used
    by the objective, preventing direct hyperparameter selection on reported test data.
    This is research-only and does not produce or promote trading signals.
    """
    if not 5 <= trials <= 30:
        raise ValueError("trials must be between 5 and 30")
    if len(candles) < 520:
        raise ValueError("Optuna tuning requires at least 520 chronological candles")
    try:
        import optuna
        from sklearn.ensemble import RandomForestClassifier
        from sklearn.metrics import accuracy_score, balanced_accuracy_score, brier_score_loss
    except ImportError as exc:
        raise RuntimeError("Install optional tuning dependencies: pip install -r requirements-ml-optuna.txt") from exc

    X=[]; y=[]
    for i in range(60, len(candles)-1):
        X.append(_features(candles, i))
        y.append(int(candles[i+1].close > candles[i].close))
    outer_split=int(len(X)*0.80)
    train_x, holdout_x=X[:outer_split], X[outer_split:]
    train_y, holdout_y=y[:outer_split], y[outer_split:]
    if len(train_x) < 300 or len(holdout_x) < 50 or len(set(train_y)) < 2:
        raise ValueError("insufficient samples or target classes for nested chronological tuning")

    # Inner expanding windows are built exclusively from the outer training segment.
    first=max(160, int(len(train_x)*0.55))
    remaining=len(train_x)-first
    if remaining < 3*25:
        raise ValueError("insufficient training samples for three inner validation windows")
    fold_size=remaining//3
    folds=[]
    for fold in range(3):
        start=first+fold*fold_size
        stop=(len(train_x) if fold==2 else start+fold_size)
        if stop-start < 25:
            raise ValueError("inner validation window is too small")
        folds.append((start, stop))

    optuna.logging.set_verbosity(optuna.logging.WARNING)
    sampler=optuna.samplers.TPESampler(seed=random_state)
    study=optuna.create_study(direction="maximize", sampler=sampler)

    def objective(trial):
        params={
            "n_estimators":trial.suggest_int("n_estimators", 80, 220, step=20),
            "max_depth":trial.suggest_int("max_depth", 3, 10),
            "min_samples_leaf":trial.suggest_int("min_samples_leaf", 2, 12),
            "max_features":trial.suggest_categorical("max_features", ["sqrt", "log2", 0.7]),
            "class_weight":"balanced_subsample",
            "random_state":random_state,
            "n_jobs":1,
        }
        scores=[]
        for start, stop in folds:
            fit_x, fit_y=train_x[:start], train_y[:start]
            valid_x, valid_y=train_x[start:stop], train_y[start:stop]
            if len(set(fit_y)) < 2:
                continue
            model=RandomForestClassifier(**params)
            model.fit(fit_x, fit_y)
            pred=model.predict(valid_x)
            scores.append(float(balanced_accuracy_score(valid_y, pred)))
        if not scores:
            raise ValueError("inner training folds do not contain both target classes")
        return sum(scores)/len(scores)

    study.optimize(objective, n_trials=trials, n_jobs=1, show_progress_bar=False)
    best_params=dict(study.best_params)
    tuned=RandomForestClassifier(**best_params, class_weight="balanced_subsample",
                                 random_state=random_state, n_jobs=1)
    tuned.fit(train_x, train_y)
    tuned_prob=[float(row[1]) for row in tuned.predict_proba(holdout_x)]
    tuned_pred=[int(v>=0.5) for v in tuned_prob]

    default=RandomForestClassifier(n_estimators=140, max_depth=6, min_samples_leaf=5,
        class_weight="balanced_subsample", random_state=random_state, n_jobs=1)
    default.fit(train_x, train_y)
    default_prob=[float(row[1]) for row in default.predict_proba(holdout_x)]
    default_pred=[int(v>=0.5) for v in default_prob]

    def metrics(name, probabilities, predictions):
        return {"model":name,
            "accuracy_pct":round(float(accuracy_score(holdout_y,predictions))*100,2),
            "balanced_accuracy_pct":round(float(balanced_accuracy_score(holdout_y,predictions))*100,2),
            "brier_score":round(float(brier_score_loss(holdout_y,probabilities)),5),
            "holdout_samples":len(holdout_y)}

    return {"optimizer":"Optuna TPE sampler","trials_requested":trials,
        "trials_completed":len(study.trials),"inner_validation_folds":len(folds),
        "inner_validation":"expanding-window; outer holdout excluded from optimization",
        "best_inner_balanced_accuracy_pct":round(float(study.best_value)*100,2),
        "best_params":best_params,
        "holdout_comparison":[metrics("optuna_tuned_random_forest",tuned_prob,tuned_pred),
                              metrics("default_random_forest",default_prob,default_pred)],
        "train_samples":len(train_y),"holdout_samples":len(holdout_y),
        "outer_split":"strict_chronological_80_20_no_shuffle",
        "execution":"paper_only",
        "warning":"Hyperparameter tuning is research-only. The outer holdout is evaluated once and must not be reused to repeatedly select models. No trading signal or profitability claim is produced."}
