"""Conditional matching with regularized covariance and explicit thin history."""
import numpy as np


def match(history, current, bandwidth=1.0, outside_distance=4.0):
    history,current = np.asarray(history,float),np.asarray(current,float)
    if history.ndim != 2 or history.shape[1] != len(current) or len(history) < 2:
        raise ValueError('State matrix and current vector do not align')
    if not np.isfinite(history).all() or not np.isfinite(current).all() or bandwidth <= 0:
        raise ValueError('State inputs must be finite; bandwidth positive')
    scale = history.std(axis=0)
    # Constant features still penalize a changed present value.
    scale = np.where(scale > 1e-8,scale,1.0)
    x = (history-current)/scale
    cov = np.atleast_2d(np.cov(history/scale,rowvar=False)) + np.eye(len(current))*1e-6
    inverse = np.linalg.pinv(cov)
    distance2 = np.einsum('ij,jk,ik->i',x,inverse,x)
    log_weights = -distance2/(2*bandwidth**2)
    weights = np.exp(log_weights-log_weights.max())
    ess = float(weights.sum()**2/(weights@weights))
    no_match = bool(np.sqrt(distance2.min()) > outside_distance)
    return weights,{'effective_trades':ess,'status':'NO PRECEDENT' if no_match else ('THIN' if ess < 30 else 'MATCHED'),
                    'nearest_distance':float(np.sqrt(distance2.min()))}
