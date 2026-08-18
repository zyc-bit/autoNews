// 头像图片的浏览器端归一化：把用户选中的任意图片压成一张小方图再上传。
//
// 这是「防止占用服务器空间」的主要手段，也是服务端不需要 Pillow 的原因：
// 出网的永远是 256×256 的 WebP（或退化的 JPEG），典型 15-40 KB，服务端只做
// 字节级校验（见 src/autonews/web/avatars.py）与 256 KB 兜底上限。
//
// 三个必须知道的浏览器坑，改动时不要「顺手简化」掉：
//   1. createImageBitmap 必须传 imageOrientation: "from-image"，否则手机照片
//      会按 EXIF 之前的原始像素方向躺着。
//   2. canvas.toBlob 对不支持的类型不抛错、也不给 null，而是静默降级成 PNG。
//      判断依据只能是结果 blob.type，写 try/catch 检测不出来。
//   3. Blob → base64 必须走 FileReader；用 btoa(String.fromCharCode(...bytes))
//      展开二十多万个元素会爆调用栈。
//
// 所有 DOM 访问都在函数体内：模块级引用 document 会让静态导出的预渲染失败。

/** 输出边长；正方形，避免各处头像位出现形变。 */
export const AVATAR_EDGE = 256;
/** 源文件大小上限：超过这个就不值得为解码等待，直接给出可读的错误。 */
export const AVATAR_MAX_SOURCE_BYTES = 12 * 1024 * 1024;
/** 编码后大小上限，与服务端的 MAX_AVATAR_BYTES 一致。 */
export const AVATAR_MAX_ENCODED_BYTES = 256 * 1024;

const PRIMARY_TYPE = "image/webp";
const FALLBACK_TYPE = "image/jpeg";
/** WebP 不可用或体积仍超限时逐级降质；最后一档仍超限才报错。 */
const FALLBACK_QUALITIES = [0.82, 0.7, 0.55];
/** JPEG 不支持 alpha，透明区域必须先铺成不透明白底，否则会变黑。 */
const FLATTEN_BACKGROUND = "#ffffff";

/** 归一化失败的可读原因，直接展示给用户。 */
export class AvatarImageError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "AvatarImageError";
  }
}

export type NormalizedAvatar = {
  /** 标准 base64（无 data URL 前缀），直接作为 dataBase64 上传。 */
  dataBase64: string;
  mimeType: string;
  byteSize: number;
};

type Source = { image: CanvasImageSource; width: number; height: number };

/** 居中裁方 → 256×256 → WebP（不支持则 JPEG）。 */
export async function normalizeAvatarFile(file: File): Promise<NormalizedAvatar> {
  if (file.type && !file.type.startsWith("image/")) {
    throw new AvatarImageError("请选择图片文件");
  }
  if (file.size > AVATAR_MAX_SOURCE_BYTES) {
    throw new AvatarImageError("图片过大，请换一张（建议小于 12 MB）");
  }

  const source = await decode(file);
  try {
    const blob = await encode(source);
    return {
      dataBase64: await toBase64(blob),
      mimeType: blob.type,
      byteSize: blob.size,
    };
  } finally {
    if (typeof ImageBitmap !== "undefined" && source.image instanceof ImageBitmap) {
      source.image.close();
    }
  }
}

async function decode(file: File): Promise<Source> {
  // imageOrientation 是 EXIF 修正：没有它手机自拍会躺着。
  if (typeof createImageBitmap === "function") {
    try {
      const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
      return { image: bitmap, width: bitmap.width, height: bitmap.height };
    } catch {
      // 部分浏览器/格式不支持 createImageBitmap，落到 <img> 解码
    }
  }
  return decodeWithImageElement(file);
}

async function decodeWithImageElement(file: File): Promise<Source> {
  const url = URL.createObjectURL(file);
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    return {
      image,
      width: image.naturalWidth || image.width,
      height: image.naturalHeight || image.height,
    };
  } catch {
    // HEIC（iPhone 原图）在 Chrome/Android 上就走到这里。
    throw new AvatarImageError("无法读取该图片，请换一张（建议 PNG 或 JPEG）");
  } finally {
    URL.revokeObjectURL(url);
  }
}

async function encode(source: Source): Promise<Blob> {
  if (source.width < 1 || source.height < 1) {
    throw new AvatarImageError("无法读取该图片，请换一张（建议 PNG 或 JPEG）");
  }

  let blob = await drawAndEncode(source, PRIMARY_TYPE, FALLBACK_QUALITIES[0]);
  // toBlob 对不支持的类型静默降级成 PNG，所以判的是结果类型而不是异常。
  if (blob.type !== PRIMARY_TYPE) {
    blob = await drawAndEncode(source, FALLBACK_TYPE, FALLBACK_QUALITIES[0]);
  }
  for (const quality of FALLBACK_QUALITIES.slice(1)) {
    if (blob.size <= AVATAR_MAX_ENCODED_BYTES) break;
    blob = await drawAndEncode(source, blob.type, quality);
  }
  if (blob.size > AVATAR_MAX_ENCODED_BYTES) {
    throw new AvatarImageError("图片压缩后仍然过大，请换一张");
  }
  return blob;
}

async function drawAndEncode(
  source: Source,
  mimeType: string,
  quality: number,
): Promise<Blob> {
  const canvas = document.createElement("canvas");
  canvas.width = AVATAR_EDGE;
  canvas.height = AVATAR_EDGE;
  const context = canvas.getContext("2d");
  if (!context) {
    throw new AvatarImageError("当前浏览器无法处理图片，请换一个浏览器再试");
  }
  if (mimeType === FALLBACK_TYPE) {
    context.fillStyle = FLATTEN_BACKGROUND;
    context.fillRect(0, 0, AVATAR_EDGE, AVATAR_EDGE);
  }
  context.imageSmoothingEnabled = true;
  context.imageSmoothingQuality = "high";
  // 居中裁出最大正方形，再缩到目标边长。
  const side = Math.min(source.width, source.height);
  context.drawImage(
    source.image,
    (source.width - side) / 2,
    (source.height - side) / 2,
    side,
    side,
    0,
    0,
    AVATAR_EDGE,
    AVATAR_EDGE,
  );
  return toBlob(canvas, mimeType, quality);
}

function toBlob(
  canvas: HTMLCanvasElement,
  mimeType: string,
  quality: number,
): Promise<Blob> {
  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (blob) => {
        if (blob) resolve(blob);
        else reject(new AvatarImageError("图片编码失败，请换一张再试"));
      },
      mimeType,
      quality,
    );
  });
}

function toBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = typeof reader.result === "string" ? reader.result : "";
      const comma = result.indexOf(",");
      if (comma < 0) {
        reject(new AvatarImageError("图片编码失败，请换一张再试"));
        return;
      }
      resolve(result.slice(comma + 1));
    };
    reader.onerror = () =>
      reject(new AvatarImageError("图片读取失败，请换一张再试"));
    reader.readAsDataURL(blob);
  });
}
