<?php

namespace App\Services;

use App\Models\Product;
use Illuminate\Database\Eloquent\Collection as EloquentCollection;
use Illuminate\Http\Client\ConnectionException;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Facades\Log;

class RecommendationService
{
    public function __construct(
        private readonly RecommendationEventService $events,
    ) {}

    public function trackAndRecommend(
        Request $request,
        Product $product,
        ?int $userId,
        string $interactionType,
    ): array {
        $this->events->record(
            $request,
            $interactionType,
            [
                'product_id' => (int) $product->id,
                'product' => $this->productSnapshot($product),
            ],
            $userId,
        );

        return $this->recommendationsFor(
            $userId,
            $request->attributes->get('anonymous_id'),
            (int) $product->id,
        );
    }

    public function recommendationsFor(
        ?int $userId,
        ?string $anonymousId,
        ?int $fallbackProductId = null,
    ): array {
        $path = $userId !== null
            ? "/api/v1/recommendations/personalized/{$userId}"
            : ($anonymousId ? '/api/v1/recommendations/personalized/anonymous' : null);
        $params = ['limit' => 4];
        if ($path === '/api/v1/recommendations/personalized/anonymous') {
            $params['anonymous_id'] = $anonymousId;
        }

        $recommendations = $path
            ? $this->itemsFrom($this->request('get', $path, $params))
            : [];

        if ($recommendations === [] && $fallbackProductId !== null) {
            $recommendations = $this->similarProducts(
                $fallbackProductId,
                $userId,
                $anonymousId,
            );
        }

        return $recommendations;
    }

    public function productsFor(array $recommendations): EloquentCollection
    {
        $ids = array_values(array_unique(array_filter(array_map(
            static fn (array $item): int => (int) ($item['product_id'] ?? 0),
            $recommendations,
        ))));

        if ($ids === []) {
            return new EloquentCollection;
        }

        $products = Product::query()
            ->where('status', 'active')
            ->where(function ($query) {
                $query->where(function ($query) {
                    $query->where('product_type', 'SHOE')
                        ->whereHas('shoesVariants', function ($query) {
                            $query->where('status', 'active')->where('quantity', '>', 0);
                        });
                })->orWhere(function ($query) {
                    $query->where('product_type', 'CLOTH')
                        ->whereHas('clothesVariants', function ($query) {
                            $query->where('status', 'active')->where('quantity', '>', 0);
                        });
                });
            })
            ->whereIn('id', $ids)
            ->with([
                'category',
                'shoe.images',
                'cloth.images',
                'shoesVariants',
                'clothesVariants',
            ])
            ->get()
            ->keyBy('id');

        return new EloquentCollection(array_values(array_filter(
            array_map(fn (int $id) => $products->get($id), $ids),
        )));
    }

    public function fallbackItems(?int $seedProductId, int $limit = 4): array
    {
        $seed = $seedProductId
            ? Product::query()->where('status', 'active')->find($seedProductId)
            : null;
        $products = Product::query()
            ->where('status', 'active')
            ->when(
                $seed?->category_id,
                fn ($query, $categoryId) => $query->where('category_id', $categoryId),
            )
            ->where('id', '!=', $seedProductId ?? 0)
            ->where(function ($query) {
                $query->where(function ($query) {
                    $query->where('product_type', 'SHOE')
                        ->whereHas('shoesVariants', function ($query) {
                            $query->where('status', 'active')->where('quantity', '>', 0);
                        });
                })->orWhere(function ($query) {
                    $query->where('product_type', 'CLOTH')
                        ->whereHas('clothesVariants', function ($query) {
                            $query->where('status', 'active')->where('quantity', '>', 0);
                        });
                });
            })
            ->orderByDesc('created_at')
            ->limit($limit)
            ->get()
            ->map(static fn (Product $product): array => [
                'product_id' => (int) $product->id,
                'reason' => 'Sản phẩm cùng danh mục, còn hàng',
            ])
            ->all();

        return $this->clientItems($products);
    }

    public function clientItems(array $recommendations): array
    {
        $products = $this->productsFor($recommendations)->keyBy('id');

        return collect($recommendations)
            ->map(function (array $item) use ($products): ?array {
                $product = $products->get((int) ($item['product_id'] ?? 0));
                if (! $product || blank($product->slug)) {
                    return null;
                }

                $detail = $product->product_type === 'SHOE' ? $product->shoe : $product->cloth;
                $variants = $product->product_type === 'SHOE'
                    ? $product->shoesVariants
                    : $product->clothesVariants;

                return [
                    'product_id' => $product->id,
                    'name' => $product->name,
                    'slug' => $product->slug,
                    'category' => $product->category?->name,
                    'product_type' => $product->product_type,
                    'image' => $detail?->primary_image ?: asset('images/placeholder.jpg'),
                    'description' => (string) ($product->description ?? ''),
                    'price' => (float) $product->base_price,
                    'stock' => (int) $variants
                        ->where('status', 'active')
                        ->sum('quantity'),
                    'sizes' => $variants->where('status', 'active')->pluck('size')->unique()->values()->all(),
                    'colors' => $variants->where('status', 'active')->pluck('color')->unique()->values()->all(),
                    'reason' => (string) ($item['reason'] ?? ''),
                ];
            })
            ->filter()
            ->values()
            ->all();
    }

    public function productSnapshot(Product $product): array
    {
        $product->loadMissing([
            'category',
            'shoe',
            'cloth',
            'shoesVariants',
            'clothesVariants',
        ]);
        $variants = $product->product_type === 'SHOE'
            ? $product->shoesVariants
            : $product->clothesVariants;
        $activeVariants = $variants->where('status', 'active');

        return [
            'product_id' => (int) $product->id,
            'category_id' => $product->category_id === null ? null : (int) $product->category_id,
            'name' => $product->name,
            'slug' => $product->slug,
            'product_type' => $product->product_type,
            'base_price' => (float) $product->base_price,
            'is_active' => $product->status === 'active',
            'description' => $product->description,
            'colors' => $activeVariants->pluck('color')->filter()->unique()->values()->all(),
            'sizes' => $activeVariants->pluck('size')->filter()->unique()->values()->all(),
            'stud_types' => $product->product_type === 'SHOE'
                ? $activeVariants->pluck('stud_type')->filter()->unique()->values()->all()
                : [],
            'silo' => $product->shoe?->silo,
            'sleeve_type' => $product->cloth?->sleeve_type,
            'stock_count' => (int) $activeVariants->sum('quantity'),
        ];
    }

    private function similarProducts(
        int $productId,
        ?int $userId,
        ?string $anonymousId,
    ): array
    {
        $identity = array_filter([
            'user_id' => $userId,
            'anonymous_id' => $anonymousId,
        ], static fn ($value): bool => $value !== null);

        return $this->itemsFrom($this->request(
            'get',
            "/api/v1/recommendations/similar/{$productId}",
            ['limit' => 4] + $identity,
        ));
    }

    private function itemsFrom(?array $response): array
    {
        $items = $response['items'] ?? [];

        return is_array($items)
            ? array_values(array_filter($items, static fn ($item): bool => is_array($item)))
            : [];
    }

    private function request(string $method, string $path, array $data = []): ?array
    {
        $baseUrl = rtrim((string) config('services.fastapi.url'), '/');
        $token = (string) config('services.fastapi.token');
        if ($baseUrl === '' || $token === '') {
            Log::warning('FastAPI recommendation integration is not configured.');

            return null;
        }

        try {
            $request = Http::acceptJson()
                ->withHeader('X-Service-Token', $token)
                ->connectTimeout(1)
                ->timeout(3);

            $response = $method === 'get'
                ? $request->get($baseUrl.$path, $data)
                : $request->post($baseUrl.$path, $data);

            if (! $response->successful()) {
                Log::warning('FastAPI recommendation request failed.', [
                    'path' => $path,
                    'status' => $response->status(),
                ]);

                return null;
            }

            $body = $response->json();
            if (! is_array($body)) {
                Log::warning('FastAPI recommendation returned an invalid response.', [
                    'path' => $path,
                ]);

                return null;
            }

            return $body;
        } catch (ConnectionException $exception) {
            Log::warning('FastAPI recommendation service is unavailable.', [
                'path' => $path,
                'exception' => $exception,
            ]);

            return null;
        }
    }
}
