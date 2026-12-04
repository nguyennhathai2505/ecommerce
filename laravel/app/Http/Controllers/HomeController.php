<?php

namespace App\Http\Controllers;

use App\Models\Category;
use App\Models\Product;
use App\Services\CategoryService;
use App\Services\RecommendationService;
use App\Services\WishlistService;
use Illuminate\Http\Request;

class HomeController extends Controller
{
    public function __construct(
        protected WishlistService $wishlistService,
        protected CategoryService $categoryService,
        protected RecommendationService $recommendationService,
    )
    {
    }

    public function index(Request $request)
    {
        $user = auth()->user();
        $newProducts = $this->wishlistService->withWishlistStatus(
            Product::where('status', 'active'),
            $user
        )
            ->with(['category', 'shoe.images', 'cloth.images', 'shoesVariants', 'clothesVariants'])
            ->orderBy('created_at', 'desc')
            ->limit(8)
            ->get();

        $popularProducts = $this->wishlistService->withWishlistStatus(
            Product::where('status', 'active'),
            $user
        )
            ->with(['category', 'shoe.images', 'cloth.images', 'shoesVariants', 'clothesVariants'])
            ->orderBy('created_at', 'desc')
            ->limit(8)
            ->get();

        $categories = $this->categoryService->getActiveCategories(Category::where('status', 'active')->get());
        $recommendationItems = $this->recommendationService->recommendationsFor(
            $user?->isCustomer() ? (int) $user->getAuthIdentifier() : null,
            $request->attributes->get('anonymous_id'),
        );
        $recommendationProducts = $this->recommendationService->productsFor($recommendationItems);
        $recommendationReasons = collect($recommendationItems)->mapWithKeys(
            static fn (array $item): array => [
                (int) ($item['product_id'] ?? 0) => (string) ($item['reason'] ?? ''),
            ],
        );

        return view('customer.home', compact(
            'newProducts',
            'popularProducts',
            'categories',
            'recommendationProducts',
            'recommendationReasons',
        ));
    }
}