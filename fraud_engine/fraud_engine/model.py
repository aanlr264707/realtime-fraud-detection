"""The fraud model: a category embedding plus a small MLP, in PyTorch.

Input normalisation is stored inside the network (as buffers), so the exported
TorchScript file takes raw feature values and the serving code can't apply the
wrong scaling.
"""

from __future__ import annotations

from typing import Dict, List, Sequence

import torch
from torch import nn

from .config import CATEGORIES

UNKNOWN_CATEGORY = "<unk>"
CATEGORY_VOCAB: List[str] = [UNKNOWN_CATEGORY, *CATEGORIES]
CATEGORY_INDEX: Dict[str, int] = {name: i for i, name in enumerate(CATEGORY_VOCAB)}


class FraudNet(nn.Module):
    """Logit of P(fraud) for a batch of transactions.

    Args:
        mean: Per-feature mean of the training data (for normalisation).
        std: Per-feature standard deviation of the training data.
        n_categories: Size of the merchant-category vocabulary.
        embedding_dim: Size of the learned category vector.
        hidden: Width of each hidden layer.
        dropout: Dropout probability between hidden layers.
    """

    def __init__(self, mean: torch.Tensor, std: torch.Tensor, n_categories: int = len(CATEGORY_VOCAB),
                 embedding_dim: int = 4, hidden: Sequence[int] = (64, 32), dropout: float = 0.1):
        super().__init__()
        assert mean.shape == std.shape and mean.dim() == 1, "FraudNet: mean/std must be 1-D and equal size"
        self.architecture = {"n_numeric": int(mean.shape[0]), "n_categories": n_categories,
                             "embedding_dim": embedding_dim, "hidden": list(hidden), "dropout": dropout}
        self.register_buffer("mean", mean.float())
        self.register_buffer("std", std.float().clamp(min=1e-3))
        self.embedding = nn.Embedding(n_categories, embedding_dim)
        layers: List[nn.Module] = []
        width = mean.shape[0] + embedding_dim
        for size in hidden:
            layers += [nn.Linear(width, size), nn.ReLU(), nn.Dropout(dropout)]
            width = size
        layers.append(nn.Linear(width, 1))
        self.mlp = nn.Sequential(*layers)

    def forward(self, numeric: torch.Tensor, category: torch.Tensor) -> torch.Tensor:
        """Score a batch.

        Args:
            numeric: ``[batch, n_features]`` raw feature values.
            category: ``[batch]`` category indices (see ``CATEGORY_INDEX``).

        Returns:
            torch.Tensor: ``[batch]`` logits.
        """
        x = (numeric - self.mean) / self.std
        x = torch.cat([x, self.embedding(category)], dim=1)
        return self.mlp(x).squeeze(-1)


def build_model(architecture: Dict) -> FraudNet:
    """An untrained FraudNet with a saved architecture (weights are loaded separately).

    Args:
        architecture: ``FraudNet.architecture`` from a bundle's metadata.

    Returns:
        FraudNet: Model with placeholder normalisation buffers.
    """
    n = architecture["n_numeric"]
    return FraudNet(torch.zeros(n), torch.ones(n), n_categories=architecture["n_categories"],
                    embedding_dim=architecture["embedding_dim"], hidden=architecture["hidden"],
                    dropout=architecture["dropout"])


def category_ids(names: Sequence[str]) -> torch.Tensor:
    """Map category names to embedding indices (unknown names -> 0).

    Args:
        names: Merchant categories.

    Returns:
        torch.Tensor: Long tensor of indices.
    """
    return torch.tensor([CATEGORY_INDEX.get(name, 0) for name in names], dtype=torch.long)
