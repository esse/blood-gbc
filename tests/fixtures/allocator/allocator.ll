; Minimal version of the Blood wasm32 runtime ABI for testing raw allocation,
; including invalid frees that the source language prevents us from writing.
target datalayout = "e-m:e-p:32:32-i64:64-n32:64-S128"
target triple = "wasm32-unknown-unknown"

declare ptr @malloc(i32) nobuiltin
declare ptr @calloc(i32, i32) nobuiltin
declare void @free(ptr) nobuiltin
declare i8 @gbc_read(i8)
declare void @gbc_write(i8, i8)
declare void @gbc_present()

define i8 @blood$allocator.main() {
  call void @gbc_present()
  br label %ready
ready:
  call void @gbc_write(i8 255, i8 2)
  br label %wait
wait:
  %state = call i8 @gbc_read(i8 255)
  %active = icmp eq i8 %state, 1
  br i1 %active, label %request, label %wait
request:
  %mode = call i8 @gbc_read(i8 254)
  %lo = call i8 @gbc_read(i8 0)
  %hi = call i8 @gbc_read(i8 1)
  %a = zext i8 %lo to i32
  %b = zext i8 %hi to i32
  %shifted = shl i32 %b, 8
  %word = or i32 %a, %shifted
  %drop = icmp eq i8 %mode, 2
  br i1 %drop, label %release, label %reserve
release:
  %ptr = inttoptr i32 %word to ptr
  call void @free(ptr %ptr)
  br label %ready
reserve:
  %zero = icmp eq i8 %mode, 1
  br i1 %zero, label %array, label %single
array:
  %arr = call ptr @calloc(i32 %a, i32 %b)
  br label %result
single:
  %block = call ptr @malloc(i32 %word)
  br label %result
result:
  %data = phi ptr [ %arr, %array ], [ %block, %single ]
  %addr = ptrtoint ptr %data to i32
  %lower = trunc i32 %addr to i8
  %upper32 = lshr i32 %addr, 8
  %upper = trunc i32 %upper32 to i8
  call void @gbc_write(i8 2, i8 %lower)
  call void @gbc_write(i8 3, i8 %upper)
  br label %ready
}

define i32 @main() {
  %ret = call i8 @blood$allocator.main()
  ret i32 0
}
