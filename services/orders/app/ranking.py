"""Product ranking: orders the product list by a popularity score, refined over
a number of iterations (the runtime setting ranking_iterations; 0 by default:
off, the list stays in ID order).

Each iteration walks every product in plain Python, so the work grows with the
setting, and it runs on every product list, cached or not. Set high, it burns
CPU on every request; since one Python process runs one thread of Python at a
time, every other endpoint waits behind it too. Expensive on purpose, for
fault F09 (CPU saturation); the fix is to compute the scores once, in the
background, not per request.
"""

from app import internal
from app.schemas import ProductOut


def rank(products: list[ProductOut]) -> list[ProductOut]:
    iterations = internal.current.get("ranking_iterations", 0)
    if not iterations:
        return products
    scores = {product.id: float(product.price_paise) for product in products}
    for step in range(1, iterations + 1):
        for product in products:
            scores[product.id] = (
                scores[product.id] * 0.9 + (product.id * step) % 97
            ) / 1.1
    return sorted(products, key=lambda product: scores[product.id], reverse=True)
