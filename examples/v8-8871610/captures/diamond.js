function sumDiamond(arr, i) {
  let x = arr[i];
  let s = (x + 1) | 0;
  return [x, s];
}

const dbl = [10, 0xbb67ae85, 7, 1.5];  // PACKED_DOUBLE_ELEMENTS
const u32 = new Uint32Array([0xbb67ae85, 0xffffffff, 42]);

%PrepareFunctionForOptimization(sumDiamond);
for (let i = 0; i < 3; i++) {
  sumDiamond(dbl, i);
  sumDiamond(u32, i);
}
%OptimizeFunctionOnNextCall(sumDiamond);
sumDiamond(u32, 0);
