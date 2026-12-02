@extends('layouts.admin')

@section('title', 'Danh mục sản phẩm')
@section('page-title', 'Danh mục sản phẩm')

@section('content')
<div class="mx-auto w-full max-w-6xl min-w-0">
    @include('admin.partials.toast')

    <div class="mb-6 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div class="min-w-0">
            <h1 class="text-2xl font-bold text-gray-900">Danh mục sản phẩm</h1>
        </div>
        <button
            type="button"
            id="open-create-category-dialog"
            class="inline-flex min-h-11 w-full shrink-0 items-center justify-center gap-2 rounded-lg bg-gray-900 px-4 py-2.5 text-sm font-medium text-white transition hover:bg-black focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gray-900 sm:w-auto"
        >
            <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4" />
            </svg>
            Thêm danh mục gốc
        </button>
    </div>

    <div class="space-y-6">
        @forelse ($categorySections as $section)
            @php
                $sectionRows = $section['rows'] ?? [];
                $root = $section['root'] ?? ($sectionRows[0] ?? null);
                $sectionCount = is_countable($sectionRows) ? count($sectionRows) : 0;
                $sectionHeadingId = 'category-section-' . ($root['id'] ?? $loop->iteration);
            @endphp
            <section
                aria-labelledby="{{ $sectionHeadingId }}"
                class="overflow-hidden rounded-xl border border-gray-200 bg-white shadow-sm"
            >
                <div class="flex flex-col gap-2 border-b border-gray-200 bg-gray-50/70 px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between sm:px-5">
                    <div class="flex min-w-0 items-start gap-2.5 sm:items-center">
                        <span class="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white text-gray-600 ring-1 ring-gray-200 sm:mt-0" aria-hidden="true">
                            <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.75" d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z" />
                            </svg>
                        </span>
                        <div class="min-w-0 flex-1">
                            <div class="flex flex-wrap items-center gap-2">
                                <h2 id="{{ $sectionHeadingId }}" class="text-base font-semibold text-gray-900 [overflow-wrap:anywhere]">
                                    {{ $root['name'] ?? 'Danh mục gốc' }}
                                </h2>
                                <span class="inline-flex shrink-0 items-center rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600">
                                    Danh mục gốc
                                </span>
                            </div>
                        </div>
                    </div>
                    <div class="flex shrink-0 items-center gap-2 text-xs font-medium text-gray-500">
                        <span>{{ $sectionCount }} danh mục</span>
                    </div>
                </div>

                <div class="w-full overflow-x-auto">
                    <table class="w-full min-w-[920px] table-fixed text-left text-sm">
                        <colgroup>
                            <col class="w-[24%]">
                            <col class="w-[22%]">
                            <col>
                            <col class="w-48">
                            <col class="w-32">
                        </colgroup>
                        <thead class="border-b border-gray-200 bg-gray-50">
                            <tr>
                                <th class="px-4 py-3 font-medium text-gray-500">Tên danh mục</th>
                                <th class="px-4 py-3 font-medium text-gray-500">Đường dẫn</th>
                                <th class="px-4 py-3 font-medium text-gray-500">Mô tả</th>
                                <th class="px-4 py-3 font-medium text-gray-500">Trạng thái</th>
                                <th class="px-4 py-3 text-center font-medium text-gray-500 whitespace-nowrap">Thao tác</th>
                            </tr>
                        </thead>
                        <tbody class="divide-y divide-gray-200">
                            @forelse ($sectionRows as $row)
                                @php
                                    $indentLevel = min(max((int) ($row['depth'] ?? 0), 0), 6);
                                    $effectiveStatus = ($row['effective_status'] ?? $row['status']) === 'active' ? 'active' : 'inactive';
                                    $isRoot = (bool) ($row['is_root'] ?? false);
                                    $ancestorsActive = (bool) ($row['ancestors_active'] ?? true);
                                    $canCreateChild = $effectiveStatus === 'active';
                                    $createChildLabel = $canCreateChild
                                        ? 'Thêm danh mục con cho ' . $row['name']
                                        : 'Không thể thêm danh mục con vì danh mục cha đang ngừng hoạt động';
                                    $descriptionPreview = \Illuminate\Support\Str::squish((string) ($row['description'] ?? ''));
                                    $hasDescription = $descriptionPreview !== '';
                                @endphp
                                <tr class="{{ $isRoot ? 'bg-slate-50/50 hover:bg-gray-50' : 'hover:bg-gray-50' }}">
                                    <td class="px-4 py-3 align-top">
                                        <div class="flex items-start gap-2" style="padding-left: {{ $indentLevel * 1.25 }}rem;">
                                            @if ($indentLevel > 0)
                                                <svg class="mt-0.5 h-4 w-4 shrink-0 text-gray-400" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                                                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M6 4v10a2 2 0 0 0 2 2h10" />
                                                </svg>
                                            @endif
                                            <span class="{{ $isRoot || $indentLevel === 0 ? 'font-semibold text-gray-900' : 'font-medium text-gray-900' }} min-w-0 [overflow-wrap:anywhere]">
                                                {{ $row['name'] }}
                                            </span>
                                            @if ($isRoot || $indentLevel === 0)
                                                <span class="shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-xs font-medium text-slate-600">Gốc</span>
                                            @endif
                                        </div>
                                    </td>
                                    <td class="px-4 py-3 align-top text-gray-600 [overflow-wrap:anywhere]">
                                        {{ $row['path'] }}
                                    </td>
                                    <td class="px-4 py-3 align-top text-gray-600">
                                        @if ($hasDescription)
                                            <p
                                                class="line-clamp-2 leading-5 [overflow-wrap:anywhere]"
                                                title="{{ $descriptionPreview }}"
                                            >{{ $descriptionPreview }}</p>
                                        @else
                                            <span class="text-gray-500">—</span>
                                        @endif
                                    </td>
                                    <td class="px-4 py-3 align-middle whitespace-nowrap">
                                        @if ($effectiveStatus === 'active')
                                            <span class="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-medium leading-4 text-emerald-700">
                                                <span class="h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-500" aria-hidden="true"></span>
                                                Đang hoạt động
                                            </span>
                                        @else
                                            <span class="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-100 px-3 py-1 text-xs font-medium leading-4 text-slate-600">
                                                <span class="h-1.5 w-1.5 shrink-0 rounded-full bg-slate-400" aria-hidden="true"></span>
                                                Ngừng hoạt động
                                            </span>
                                        @endif
                                    </td>
                                    <td class="px-4 py-3 align-middle whitespace-nowrap text-center">
                                        <div class="inline-flex items-center justify-center gap-2">
                                            <button
                                                type="button"
                                                data-open-create-child-category
                                                data-parent-id="{{ $row['id'] }}"
                                                data-parent-name="{{ $row['name'] }}"
                                                data-parent-path="{{ $row['path'] }}"
                                                @disabled(!$canCreateChild)
                                                aria-label="{{ $createChildLabel }}"
                                                title="{{ $createChildLabel }}"
                                                class="inline-flex h-10 w-10 items-center justify-center rounded-lg border border-gray-300 bg-white text-gray-700 transition hover:bg-gray-50 hover:text-gray-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gray-900 disabled:cursor-not-allowed disabled:border-gray-200 disabled:bg-gray-100 disabled:text-gray-400 disabled:hover:bg-gray-100 disabled:hover:text-gray-400"
                                            >
                                                <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                                                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4" />
                                                </svg>
                                            </button>
                                            <button
                                                type="button"
                                                data-open-edit-category-dialog
                                                data-category-id="{{ $row['id'] }}"
                                                data-category-name="{{ $row['name'] }}"
                                                data-category-path="{{ $row['path'] }}"
                                                data-description="{{ $row['description'] ?? '' }}"
                                                data-status="{{ $row['status'] }}"
                                                data-effective-status="{{ $effectiveStatus }}"
                                                data-is-root="{{ ($row['is_protected_root'] ?? false) ? 'true' : 'false' }}"
                                                data-ancestors-active="{{ $ancestorsActive ? 'true' : 'false' }}"
                                                data-update-url="{{ route('admin.categories.update', $row['id']) }}"
                                                aria-label="Chỉnh sửa {{ $row['name'] }}"
                                                title="Chỉnh sửa {{ $row['name'] }}"
                                                class="inline-flex h-10 w-10 items-center justify-center rounded-lg border border-gray-300 bg-white text-gray-700 transition hover:bg-gray-50 hover:text-gray-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gray-900"
                                            >
                                                <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                                                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M11 5H6a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-5m-1.414-9.414a2 2 0 1 1 2.828 2.828L11.828 15H9v-2.828l8.586-8.586Z" />
                                                </svg>
                                            </button>
                                        </div>
                                    </td>
                                </tr>
                            @empty
                                <tr>
                                    <td colspan="5" class="px-4 py-8 text-center text-gray-500">
                                        Chưa có danh mục nào trong nhóm này.
                                    </td>
                                </tr>
                            @endforelse
                        </tbody>
                    </table>
                </div>
            </section>
        @empty
            <div class="rounded-xl border border-gray-200 bg-white px-6 py-12 text-center shadow-sm">
                <div class="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-full bg-gray-100 text-gray-500">
                    <svg class="h-6 w-6" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.75" d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z" />
                    </svg>
                </div>
                <p class="text-sm font-medium text-gray-900">Chưa có danh mục sản phẩm nào.</p>
                <p class="mt-1 text-sm text-gray-500">Nhấn nút "Thêm danh mục gốc" ở góc trên để tạo danh mục gốc đầu tiên.</p>
            </div>
        @endforelse
    </div>
</div>

@include('admin.categories.partials.create-form', ['parentOptions' => $parentOptions])
@include('admin.categories.partials.edit-form', ['editingCategory' => $editingCategory])
@endsection
