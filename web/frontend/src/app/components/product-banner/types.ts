import { APP_STORE_HARDWARE_PRODUCT } from '@/src/constants/app-store-hardware-product';

export const PRODUCT_INFO = {
  name: APP_STORE_HARDWARE_PRODUCT.name,
  price: APP_STORE_HARDWARE_PRODUCT.displayPrice,
  url: APP_STORE_HARDWARE_PRODUCT.marketplaceOrderUrl,
  shipping: APP_STORE_HARDWARE_PRODUCT.shipping,
  images: APP_STORE_HARDWARE_PRODUCT.images,
} as const;
