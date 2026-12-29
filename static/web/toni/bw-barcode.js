// Reads the first barcode or Data Matrix code from a picture with the vendored zxing-wasm, loaded at the first call.
// The library's default address for its .wasm file is a foreign CDN, so the app's own address always overrides it.
// A picture without a code is no error: the result is null.
// A Blob may be JPEG, PNG or BMP; WebP and HEIC must go through a canvas.
// UPC-A is returned as EAN-13 with a leading 0 (13 digits) whenever EAN13 is in formats, and as UPCA (still 13 digits) with UPCA alone.

let loading = null;

function load(reader, wasm) {
  if (!loading) {
    const attempt = (async () => {
      const library = await import(reader);
      try {
        await library.prepareZXingModule({ overrides: { locateFile: () => wasm }, fireImmediately: true });
      } catch (error) {
        library.purgeZXingModule();
        throw error;
      }
      return library;
    })();
    loading = attempt;
    // A failed load is forgotten, so that the next call tries again.
    attempt.catch(() => {
      if (loading === attempt) loading = null;
    });
  }
  return loading;
}

// binarizer: how the library tells black from white; LocalAverage is its own default.
export async function readBarcode(image, formats, { reader, wasm, binarizer = 'LocalAverage' } = {}) {
  // Without both addresses the library's own CDN default could be used, so nothing is loaded.
  if (!reader || !wasm) throw new TypeError('readBarcode needs the addresses of the reader and of the wasm file');
  // The library reads an empty list as "every format", so the caller must name what it wants.
  if (!Array.isArray(formats) || !formats.length) throw new TypeError('readBarcode needs a list of formats');
  const canvas = typeof image.getContext === 'function';
  if (canvas && !(image.width > 0 && image.height > 0)) throw new TypeError('readBarcode needs a canvas with a size');
  // A canvas is read at once, before the picture on it can change.
  const input = canvas
    ? image.getContext('2d').getImageData(0, 0, image.width, image.height)
    : image;
  const library = await load(reader, wasm);
  const [code] = await library.readBarcodes(input, { formats, tryHarder: true, maxNumberOfSymbols: 1, binarizer });
  return code ? { format: code.format, text: code.text } : null;
}
