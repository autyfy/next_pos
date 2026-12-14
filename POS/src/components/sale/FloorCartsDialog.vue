<template>
	<Dialog
		v-model="show"
		:options="{ title: __('Fetch from Floor'), size: 'lg' }"
	>
		<template #body-content>
			<div class="flex flex-col gap-3">
				<div class="flex items-center justify-between">
					<p class="text-xs text-gray-500">
						{{ __('Carts saved on the floor in Autyfy for store {0}', [posProfile]) }}
					</p>
					<button
						type="button"
						class="text-xs font-medium text-blue-600 hover:text-blue-800 disabled:text-gray-400"
						:disabled="loading || picking"
						@click="loadCarts"
					>
						{{ loading ? __('Loading...') : __('Refresh') }}
					</button>
				</div>

				<div v-if="error" class="bg-red-50 border border-red-200 rounded-lg p-3 text-xs text-red-700">
					{{ error }}
				</div>

				<div v-if="loading && carts.length === 0" class="text-center py-8 text-sm text-gray-500">
					{{ __('Fetching carts...') }}
				</div>

				<div v-else-if="!loading && !error && carts.length === 0" class="text-center py-8">
					<p class="text-sm font-medium text-gray-900">{{ __('No carts waiting') }}</p>
					<p class="text-xs text-gray-500 mt-1">{{ __('Carts saved on the floor will show here') }}</p>
				</div>

				<div v-else class="flex flex-col gap-2 max-h-96 overflow-y-auto">
					<div
						v-for="cart in carts"
						:key="cart.handoff_token"
						class="bg-white border border-gray-200 rounded-lg p-3 transition-all"
						:class="picking ? 'opacity-60' : 'hover:border-blue-400 cursor-pointer'"
						@click="!picking && pick(cart)"
					>
						<div class="flex items-start justify-between gap-3">
							<div class="flex-1 min-w-0">
								<h4 class="text-sm font-semibold text-gray-900 truncate">
									{{ cart.customer_name || cart.customer_phone || __('Walk-in customer') }}
								</h4>
								<p v-if="cart.customer_phone && cart.customer_name" class="text-xs text-gray-500">
									{{ cart.customer_phone }}
								</p>
								<p class="text-xs text-gray-600 mt-1 truncate">{{ cart.items_preview }}</p>
								<p class="text-[11px] text-gray-400 mt-1">
									{{ __('{0} items', [cart.total_qty]) }}
									<span v-if="cart.created_by"> · {{ __('by {0}', [cart.created_by]) }}</span>
									<span v-if="cart.created_ago"> · {{ cart.created_ago }}</span>
								</p>
							</div>
							<div class="flex flex-col items-end gap-2 flex-shrink-0">
								<span
									class="text-[10px] font-semibold uppercase px-2 py-0.5 rounded-full"
									:class="cart.status === 'wip' ? 'bg-amber-100 text-amber-700' : 'bg-green-100 text-green-700'"
								>
									{{ cart.status === 'wip' ? __('In progress') : __('Open') }}
								</span>
								<span v-if="pickingToken === cart.handoff_token" class="text-[11px] text-blue-600">
									{{ __('Loading...') }}
								</span>
							</div>
						</div>
					</div>
				</div>
			</div>
		</template>
	</Dialog>
</template>

<script setup>
import { call } from "@/utils/apiWrapper"
import { Dialog } from "frappe-ui"
import { ref, watch } from "vue"

const props = defineProps({
	modelValue: { type: Boolean, default: false },
	posProfile: { type: String, default: "" },
})

const emit = defineEmits(["update:modelValue", "cart-picked"])

const show = ref(props.modelValue)
const carts = ref([])
const loading = ref(false)
const picking = ref(false)
const pickingToken = ref(null)
const error = ref("")

watch(() => props.modelValue, (val) => {
	show.value = val
	if (val) loadCarts()
})
watch(show, (val) => emit("update:modelValue", val))

function errorText(e) {
	return e?.messages?.[0] || e?.message || __("Something went wrong")
}

async function loadCarts() {
	if (!props.posProfile) return
	loading.value = true
	error.value = ""
	try {
		carts.value = (await call("pos_next.api.floor_pos.list_floor_carts", {
			pos_profile: props.posProfile,
		})) || []
	} catch (e) {
		error.value = errorText(e)
		carts.value = []
	} finally {
		loading.value = false
	}
}

async function pick(cart) {
	picking.value = true
	pickingToken.value = cart.handoff_token
	error.value = ""
	try {
		const result = await call("pos_next.api.floor_pos.pick_floor_cart", {
			pos_profile: props.posProfile,
			handoff_token: cart.handoff_token,
		})
		emit("cart-picked", result)
		show.value = false
	} catch (e) {
		error.value = errorText(e)
	} finally {
		picking.value = false
		pickingToken.value = null
	}
}
</script>
