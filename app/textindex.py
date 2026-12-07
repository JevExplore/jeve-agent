"""키워드 검색 (BM25). 한국어는 띄어쓰기가 사람마다 달라서 단어와 글자 2개씩 묶음을 함께 색인한다.

형태소 분석기는 쓰지 않는다 (README 5-3). 사전이나 master로 표기를 맞추지도 않는다.
"""
import math
import re
from collections import Counter

import numpy as np

WORD = re.compile(r"[0-9a-z가-힣+#]+")


def tokenize(text):
    words = WORD.findall((text or "").lower())
    tokens = list(words)
    for w in words:
        if len(w) >= 3:
            tokens += [w[i:i + 2] for i in range(len(w) - 1)]
    return tokens


class BM25:
    def __init__(self, documents, k1=1.2, b=0.75):
        self.k1, self.b = k1, b
        self.tfs = [Counter(tokenize(d)) for d in documents]
        self.lengths = np.array([sum(tf.values()) for tf in self.tfs], dtype=float)
        self.average = float(self.lengths.mean()) if len(documents) else 0.0
        df = Counter(t for tf in self.tfs for t in tf)
        n = len(documents)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self.postings = {}
        for i, tf in enumerate(self.tfs):
            for t, c in tf.items():
                self.postings.setdefault(t, []).append((i, c))

    def scores(self, query):
        out = np.zeros(len(self.tfs))
        norm = self.k1 * (1 - self.b + self.b * self.lengths / (self.average or 1))
        for t in set(tokenize(query)):
            for i, c in self.postings.get(t, ()):
                out[i] += self.idf[t] * c * (self.k1 + 1) / (c + norm[i])
        return out
